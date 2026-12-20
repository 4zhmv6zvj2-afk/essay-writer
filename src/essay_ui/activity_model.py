"""Pure, zero-I/O view-model builder for the Progress & Review companion tab.

Strictly stdlib-only and independent of ``sources_model.py`` so ``essay_ui`` stays
a cycle-free DAG with zero filesystem, SQLite, or network imports.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

ACTIVITY_VIEW_SCHEMA_VERSION: Final[int] = 1

RoleId = Literal["you", "writer", "fact_check", "reviewer"]
FlowNodeId = Literal["you", "writer", "fact_check", "reviewer", "final"]
Tone = Literal["neutral", "info", "ok", "warn", "danger"]
ChangeSeverity = Literal["blocker", "advisory"]
ClaimCheckStatus = Literal["Supported", "Needs revision"]

_BIDI_CONTROL_CHARS: Final[frozenset[str]] = frozenset(
    {
        "\u061c",
        "\u200e",
        "\u200f",
        "\u202a",
        "\u202b",
        "\u202c",
        "\u202d",
        "\u202e",
        "\u2066",
        "\u2067",
        "\u2068",
        "\u2069",
    }
)
_HEX_DIGITS: Final[frozenset[str]] = frozenset("0123456789abcdefABCDEF")

_ROLE_META: Final[dict[RoleId, tuple[str, str, str]]] = {
    "you": (
        "You",
        "Your notes & approvals",
        "Final say · Approves plan & draft",
    ),
    "writer": (
        "Writer",
        "Researches & drafts your essay",
        "Drafts essay · Cannot self-approve",
    ),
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
_ROLE_ORDER: Final[tuple[RoleId, ...]] = ("you", "writer", "fact_check", "reviewer")
_NODE_LABELS: Final[dict[FlowNodeId, str]] = {
    "you": "You",
    "writer": "Writer",
    "fact_check": "Fact Check",
    "reviewer": "Independent Reviewer",
    "final": "Final Word",
}

_DELIVERABLE_LABELS: Final[dict[str, str]] = {
    "docx_path": "Final essay (.docx)",
    "findings_path": "Review findings (.docx)",
    "comments_path": "Comments copy (.docx)",
    "track_changes_path": "Tracked changes (.docx)",
}

_IGNORED_EVENTS: Final[frozenset[str]] = frozenset(
    {
        "version_archived",
        "profile_saved",
        "contract_saved",
        "evidence_saved",
        "claim_graph_saved",
        "word_count_acknowledged",
        "writing_sheet_status_updated",
    }
)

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

_MAX_TEXT_CHARS: Final[int] = 600
_MAX_TITLE_CHARS: Final[int] = 180
_MAX_FILENAME_CHARS: Final[int] = 160
_MAX_FACT_CHECK_ITEMS: Final[int] = 12
_MAX_CHANGES: Final[int] = 40
_MAX_CLAIM_CHECKS: Final[int] = 40

_BANNED_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"read-only\s+db", re.IGNORECASE),
    re.compile(r"\?mode=ro", re.IGNORECASE),
    re.compile(r"sequence\.db", re.IGNORECASE),
    re.compile(r"pending_tx[a-z0-9_]*", re.IGNORECASE),
    re.compile(r"[a-z0-9_]*_sha256", re.IGNORECASE),
    re.compile(r"ir_sha256", re.IGNORECASE),
    re.compile(r"\bRevisionTicket\b", re.IGNORECASE),
    re.compile(r"\bClaimSupportNote\b", re.IGNORECASE),
    re.compile(r"\bManuscriptIR\b", re.IGNORECASE),
    re.compile(r"\bprovenance\b", re.IGNORECASE),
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
_EMPTY_PARENS_RE: Final[re.Pattern[str]] = re.compile(r"\(\s*[,;:\s]*\)")
_MULTI_PUNCT_RE: Final[re.Pattern[str]] = re.compile(r"\s+([,.;:])")
_WHITESPACE_RE: Final[re.Pattern[str]] = re.compile(r"\s+")
_REDUNDANT_COMMA_RE: Final[re.Pattern[str]] = re.compile(r",\s*,+")


def _strip_control_and_bidi(text: str) -> str:
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if code in (0x09, 0x0A, 0x0D):
            out.append(" ")
        elif code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            continue
        else:
            out.append(ch)
    return "".join(out)


def _sanitize_student_text(text: object, *, max_chars: int = _MAX_TEXT_CHARS) -> str:
    """Return plain-English text free of control/bidi chars, internal tokens, and hex hashes."""
    if not isinstance(text, str):
        return ""
    cleaned = _strip_control_and_bidi(text)
    if not cleaned.strip():
        return ""
    for pat in _BANNED_PATTERNS:
        cleaned = pat.sub("", cleaned)
    cleaned = _HEX_LONG_RE.sub("", cleaned)
    cleaned = _HEX_MIXED_RE.sub("", cleaned)
    cleaned = _EMPTY_PARENS_RE.sub("", cleaned)
    cleaned = _REDUNDANT_COMMA_RE.sub(",", cleaned)
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip()
    cleaned = _MULTI_PUNCT_RE.sub(r"\1", cleaned)
    cleaned = cleaned.strip(" ,;:-—–")
    if len(cleaned) > max_chars:
        return f"{cleaned[: max_chars - 1].rstrip()}…"
    return cleaned


def _sanitize_filename(raw: object) -> str:
    if not isinstance(raw, str):
        return ""
    cleaned = _strip_control_and_bidi(raw).replace("\\", "/").strip()
    if not cleaned or ".." in cleaned.split("/"):
        return ""
    base = cleaned.rsplit("/", 1)[-1].strip()
    if not base or not base.lower().endswith(".docx") or base.lower() == ".docx":
        return ""
    safe = _sanitize_student_text(base, max_chars=_MAX_FILENAME_CHARS)
    if not safe or not safe.lower().endswith(".docx") or safe.lower() == ".docx":
        return ""
    return safe


def _has_forbidden_control_or_bidi(text: str) -> bool:
    for ch in text:
        code = ord(ch)
        if code <= 0x1F or code == 0x7F or (0x80 <= code <= 0x9F) or ch in _BIDI_CONTROL_CHARS:
            return True
    return False


def _percent_decode_strict(raw_path: str) -> str | None:
    out = bytearray()
    i = 0
    length = len(raw_path)
    while i < length:
        ch = raw_path[i]
        if ch == "%":
            if i + 2 >= length:
                return None
            h1 = raw_path[i + 1]
            h2 = raw_path[i + 2]
            if h1 not in _HEX_DIGITS or h2 not in _HEX_DIGITS:
                return None
            out.append(int(h1 + h2, 16))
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


def _validate_docx_file_uri(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    if not raw.startswith("file:///"):
        return None
    if "\\" in raw or "?" in raw or "#" in raw:
        return None
    if _has_forbidden_control_or_bidi(raw):
        return None
    decoded = _percent_decode_strict(raw[7:])
    if decoded is None:
        return None
    if "\\" in decoded or _has_forbidden_control_or_bidi(decoded):
        return None
    if not decoded.startswith("/"):
        return None
    segments = decoded.split("/")
    if any(seg == ".." for seg in segments):
        return None
    filename = segments[-1].strip()
    if not filename or filename.lower() == ".docx" or not filename.lower().endswith(".docx"):
        return None
    return raw


def _as_mapping(value: object) -> Mapping[str, Any] | None:
    if value is None:
        return None
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        mapped = to_dict()
        if isinstance(mapped, Mapping):
            return mapped
    return None


def _as_seq(value: object) -> Sequence[Any]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        return ()
    return value


def _str(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _nonneg_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _prettify_section_id(section_id: str) -> str:
    raw = _sanitize_student_text(section_id, max_chars=80)
    if not raw:
        return "Draft"
    spaced = raw.replace("_", " ").replace("-", " ")
    words = [w for w in spaced.split() if w]
    if not words:
        return "Draft"
    return " ".join(
        f"Section {w}" if w.isdigit() else w[0].upper() + w[1:] if len(w) > 1 else w.upper()
        for w in words
    )


def _humanize_blocker_code(code: str) -> str:
    cleaned = code.strip().lower()
    if cleaned in _BLOCKER_CODE_LABELS:
        return _BLOCKER_CODE_LABELS[cleaned]
    if cleaned.startswith("citation-"):
        return "A citation or quote check needs attention."
    if cleaned.startswith("contract-"):
        return "An assignment brief requirement needs attention."
    if cleaned.startswith("visual-"):
        return "A table or figure needs formatting or citation fixes."
    if cleaned.startswith("preservation-"):
        return "Check that your own sentences and notes were preserved."
    if cleaned.startswith("stylometry-"):
        return "Writing style differs from your saved voice notes."
    if cleaned.startswith("claim-graph-") or cleaned.startswith("claim_graph-"):
        return "Check that every argument point links to a verified source."
    return "An automatic check flagged an item to fix."


def _plural_changes(count: int) -> str:
    return "1 change requested" if count == 1 else f"{count} changes requested"


@dataclass(frozen=True)
class ActivityRoleSummary:
    role_id: RoleId
    label: str
    description: str
    badge: str
    status_label: str
    tone: Tone
    step_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "role_id": self.role_id,
            "label": self.label,
            "description": self.description,
            "badge": self.badge,
            "status_label": self.status_label,
            "tone": self.tone,
            "step_count": self.step_count,
        }


@dataclass(frozen=True)
class ActivityFlowEdge:
    edge_id: str
    from_node: FlowNodeId
    to_node: FlowNodeId
    label: str
    tone: Tone
    active: bool
    event_ids: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "from_node": self.from_node,
            "to_node": self.to_node,
            "label": self.label,
            "tone": self.tone,
            "active": self.active,
            "event_ids": list(self.event_ids),
        }


@dataclass(frozen=True)
class ActivityRequestedChange:
    section_label: str
    reason: str
    excerpt: str
    suggested_action: str
    severity: ChangeSeverity = "blocker"

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_label": self.section_label,
            "reason": self.reason,
            "excerpt": self.excerpt,
            "suggested_action": self.suggested_action,
            "severity": self.severity,
        }


@dataclass(frozen=True)
class ActivityClaimCheck:
    section_label: str
    source_id: str
    status_label: ClaimCheckStatus
    essay_claim: str
    source_says: str
    suggested_fix: str
    severity: ChangeSeverity = "advisory"

    def to_dict(self) -> dict[str, Any]:
        return {
            "section_label": self.section_label,
            "source_id": self.source_id,
            "status_label": self.status_label,
            "essay_claim": self.essay_claim,
            "source_says": self.source_says,
            "suggested_fix": self.suggested_fix,
            "severity": self.severity,
        }


@dataclass(frozen=True)
class ActivityDeliverable:
    key: str
    label: str
    filename: str
    file_uri: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "filename": self.filename,
            "file_uri": self.file_uri,
        }


@dataclass(frozen=True)
class ActivityTimelineEvent:
    event_id: str
    kind: str
    sender_role: RoleId
    recipient_role: FlowNodeId
    sender_label: str
    recipient_label: str
    title: str
    summary: str
    timestamp: str
    round_label: str
    review_round: int | None
    status_label: str
    tone: Tone
    draft_match_label: str
    draft_is_current: bool
    updated_sections: tuple[str, ...]
    examiner_summary: str
    requested_changes: tuple[ActivityRequestedChange, ...]
    claim_checks: tuple[ActivityClaimCheck, ...]
    fact_check_items: tuple[str, ...]
    deliverables: tuple[ActivityDeliverable, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "kind": self.kind,
            "sender_role": self.sender_role,
            "recipient_role": self.recipient_role,
            "sender_label": self.sender_label,
            "recipient_label": self.recipient_label,
            "title": self.title,
            "summary": self.summary,
            "timestamp": self.timestamp,
            "round_label": self.round_label,
            "review_round": self.review_round,
            "status_label": self.status_label,
            "tone": self.tone,
            "draft_match_label": self.draft_match_label,
            "draft_is_current": self.draft_is_current,
            "updated_sections": list(self.updated_sections),
            "examiner_summary": self.examiner_summary,
            "requested_changes": [c.to_dict() for c in self.requested_changes],
            "claim_checks": [c.to_dict() for c in self.claim_checks],
            "fact_check_items": list(self.fact_check_items),
            "deliverables": [d.to_dict() for d in self.deliverables],
        }


@dataclass(frozen=True)
class FinalWordReadiness:
    is_ready: bool
    headline: str
    detail: str
    status_label: str
    tone: Tone
    deliverables: tuple[ActivityDeliverable, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_ready": self.is_ready,
            "headline": self.headline,
            "detail": self.detail,
            "status_label": self.status_label,
            "tone": self.tone,
            "deliverables": [d.to_dict() for d in self.deliverables],
        }


@dataclass(frozen=True)
class ActivityViewPayload:
    schema_version: int
    ui_language: str
    roles: tuple[ActivityRoleSummary, ...]
    flow_edges: tuple[ActivityFlowEdge, ...]
    events: tuple[ActivityTimelineEvent, ...]
    readiness: FinalWordReadiness
    latest_draft_number: int | None
    review_round_count: int
    empty_reason: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "ui_language": self.ui_language,
            "roles": [r.to_dict() for r in self.roles],
            "flow_edges": [e.to_dict() for e in self.flow_edges],
            "events": [e.to_dict() for e in self.events],
            "readiness": self.readiness.to_dict(),
            "latest_draft_number": self.latest_draft_number,
            "review_round_count": self.review_round_count,
            "empty_reason": self.empty_reason,
        }


def _section_fingerprint(sec: Mapping[str, Any]) -> str:
    parts: list[str] = [_str(sec.get("heading")).strip()]
    for raw_para in _as_seq(sec.get("paragraphs")):
        for raw_unit in _as_seq(raw_para):
            unit = _as_mapping(raw_unit)
            if unit is not None:
                parts.append(_str(unit.get("text")).strip())
    for raw_vis in _as_seq(sec.get("visuals")):
        vis = _as_mapping(raw_vis)
        if vis is not None:
            parts.append(_str(vis.get("label")).strip())
            parts.append(_str(vis.get("caption")).strip())
            parts.append(_str(vis.get("source_note")).strip())
    return "\n".join(parts)


def _index_revisions(
    revisions: Sequence[Mapping[str, Any] | object],
) -> tuple[
    list[tuple[int, str, str]],
    dict[str, int],
    dict[str, str],
    dict[int, tuple[str, ...]],
    int | None,
    str,
]:
    entries: list[tuple[int, str, str, Mapping[str, Any]]] = []
    for raw in revisions:
        m = _as_mapping(raw)
        if m is None:
            continue
        rev = _nonneg_int(m.get("revision"))
        if rev is None:
            continue
        sha = _str(m.get("ir_sha256")).strip()
        ts = _sanitize_student_text(m.get("created_at"), max_chars=48)
        entries.append((rev, sha, ts, m))
    entries.sort(key=lambda item: item[0])

    rev_meta: list[tuple[int, str, str]] = []
    rev_by_sha: dict[str, int] = {}
    section_headings: dict[str, str] = {}
    updated_sections: dict[int, tuple[str, ...]] = {}
    prev_fingerprints: dict[str, str] | None = None

    for rev, sha, ts, m in entries:
        rev_meta.append((rev, sha, ts))
        if sha:
            rev_by_sha[sha] = rev
        curr_fingerprints: dict[str, str] = {}
        curr_order: list[str] = []
        for raw_sec in _as_seq(m.get("sections")):
            sec = _as_mapping(raw_sec)
            if sec is None:
                continue
            sid = _str(sec.get("section_id")).strip()
            heading = _sanitize_student_text(sec.get("heading"), max_chars=120)
            if sid:
                curr_order.append(sid)
                if heading:
                    section_headings[sid] = heading
                curr_fingerprints[sid] = _section_fingerprint(sec)

        changed_labels: list[str] = []
        if prev_fingerprints is not None:
            for sid in curr_order:
                if prev_fingerprints.get(sid) != curr_fingerprints.get(sid):
                    label = section_headings.get(sid) or _prettify_section_id(sid)
                    if label and label not in changed_labels:
                        changed_labels.append(label)
        if not changed_labels and prev_fingerprints is not None:
            for raw_diff in _as_seq(m.get("student_revision_log")):
                diff = _as_mapping(raw_diff)
                if diff is None:
                    continue
                if _nonneg_int(diff.get("revision")) != rev:
                    continue
                sid = _str(diff.get("section_id")).strip()
                if sid:
                    label = section_headings.get(sid) or _prettify_section_id(sid)
                    if label and label not in changed_labels:
                        changed_labels.append(label)
        updated_sections[rev] = tuple(changed_labels)
        prev_fingerprints = curr_fingerprints

    latest_rev = rev_meta[-1][0] if rev_meta else None
    latest_sha = rev_meta[-1][1] if rev_meta else ""
    return rev_meta, rev_by_sha, section_headings, updated_sections, latest_rev, latest_sha


def _coerce_deliverables(
    raw_deliverables: Sequence[Mapping[str, Any] | object],
) -> tuple[ActivityDeliverable, ...]:
    out: list[ActivityDeliverable] = []
    seen_keys: set[str] = set()
    for raw in raw_deliverables:
        m = _as_mapping(raw)
        if m is None:
            continue
        key = _str(m.get("key")).strip()
        if key not in _DELIVERABLE_LABELS or key in seen_keys:
            continue
        filename = _sanitize_filename(m.get("filename"))
        if not filename:
            continue
        file_uri = _validate_docx_file_uri(m.get("file_uri"))
        seen_keys.add(key)
        out.append(
            ActivityDeliverable(
                key=key,
                label=_DELIVERABLE_LABELS[key],
                filename=filename,
                file_uri=file_uri,
            )
        )
    return tuple(out)


def _extract_section_label(
    section_id: str,
    section_headings: Mapping[str, str],
) -> str:
    cleaned = section_id.strip()
    if cleaned and cleaned in section_headings:
        return section_headings[cleaned]
    return _prettify_section_id(cleaned)


def _build_requested_changes(
    verdict_map: Mapping[str, Any],
    section_headings: Mapping[str, str],
) -> tuple[ActivityRequestedChange, ...]:
    changes: list[ActivityRequestedChange] = []
    covered_keys: set[tuple[str, str]] = set()

    for raw_ticket in _as_seq(verdict_map.get("revision_tickets")):
        ticket = _as_mapping(raw_ticket)
        if ticket is None:
            continue
        sec_id = _str(ticket.get("section_id")).strip()
        sent_id = _str(ticket.get("sentence_id")).strip()
        excerpt = _sanitize_student_text(ticket.get("excerpt"), max_chars=260)
        reason = _sanitize_student_text(ticket.get("reason"), max_chars=360)
        action = _sanitize_student_text(ticket.get("suggested_action"), max_chars=360)
        if not reason and not action:
            continue
        changes.append(
            ActivityRequestedChange(
                section_label=_extract_section_label(sec_id, section_headings),
                reason=reason or "Please update this part of the draft.",
                excerpt=excerpt,
                suggested_action=action,
                severity="blocker",
            )
        )
        if sec_id:
            if sent_id:
                covered_keys.add((sec_id, sent_id))
            if excerpt:
                covered_keys.add((sec_id, excerpt.lower()))
        if len(changes) >= _MAX_CHANGES:
            return tuple(changes)

    for raw_finding in _as_seq(verdict_map.get("craft_findings")):
        finding = _as_mapping(raw_finding)
        if finding is None or _str(finding.get("severity")).strip() != "blocker":
            continue
        sec_id = _str(finding.get("section_id")).strip()
        sent_id = _str(finding.get("sentence_id")).strip()
        excerpt = _sanitize_student_text(finding.get("excerpt"), max_chars=260)
        if sec_id and (
            (sent_id and (sec_id, sent_id) in covered_keys)
            or (excerpt and (sec_id, excerpt.lower()) in covered_keys)
        ):
            continue
        reason = _sanitize_student_text(finding.get("message"), max_chars=360)
        action = _sanitize_student_text(finding.get("remediation"), max_chars=360)
        if not reason and not action:
            continue
        changes.append(
            ActivityRequestedChange(
                section_label=_extract_section_label(sec_id, section_headings),
                reason=reason or "Please revise this section before final approval.",
                excerpt=excerpt,
                suggested_action=action,
                severity="blocker",
            )
        )
        if len(changes) >= _MAX_CHANGES:
            break
    return tuple(changes)


def _build_claim_checks(
    verdict_map: Mapping[str, Any],
    section_headings: Mapping[str, str],
) -> tuple[ActivityClaimCheck, ...]:
    checks: list[ActivityClaimCheck] = []
    for raw_note in _as_seq(verdict_map.get("claim_support_notes")):
        note = _as_mapping(raw_note)
        if note is None:
            continue
        sec_id = _str(note.get("section_id")).strip()
        source_id = _sanitize_student_text(note.get("source_id"), max_chars=24)
        essay_claim = _sanitize_student_text(note.get("essay_claim"), max_chars=300)
        source_says = _sanitize_student_text(note.get("source_says"), max_chars=300)
        suggested_fix = _sanitize_student_text(note.get("suggested_fix"), max_chars=300)
        raw_sev = _str(note.get("severity")).strip()
        severity: ChangeSeverity = "blocker" if raw_sev == "blocker" else "advisory"
        status_label: ClaimCheckStatus = (
            "Needs revision" if severity == "blocker" or suggested_fix else "Supported"
        )
        checks.append(
            ActivityClaimCheck(
                section_label=_extract_section_label(sec_id, section_headings),
                source_id=source_id,
                status_label=status_label,
                essay_claim=essay_claim,
                source_says=source_says,
                suggested_fix=suggested_fix,
                severity=severity,
            )
        )
        if len(checks) >= _MAX_CLAIM_CHECKS:
            break
    return tuple(checks)


def _build_fact_check_items(details: Mapping[str, Any]) -> tuple[str, ...]:
    items: list[str] = []
    raw_codes = _as_seq(details.get("blocker_codes"))
    seen: set[str] = set()
    for code in raw_codes:
        if isinstance(code, str) and code.strip():
            human = _humanize_blocker_code(code)
            if human not in seen:
                seen.add(human)
                items.append(human)
        if len(items) >= _MAX_FACT_CHECK_ITEMS:
            return tuple(items)
    raw_counts = _as_mapping(details.get("blocker_code_counts"))
    if raw_counts is not None:
        for code in raw_counts:
            if isinstance(code, str) and code.strip():
                human = _humanize_blocker_code(code)
                if human not in seen:
                    seen.add(human)
                    items.append(human)
            if len(items) >= _MAX_FACT_CHECK_ITEMS:
                break
    if not items:
        items.append("Some quotes, page numbers, or brief requirements need checking.")
    return tuple(items)


def _make_event(
    *,
    event_id: str,
    kind: str,
    sender_role: RoleId,
    recipient_role: FlowNodeId,
    title: str,
    summary: str = "",
    timestamp: str = "",
    round_label: str = "",
    review_round: int | None = None,
    status_label: str = "",
    tone: Tone = "neutral",
    draft_match_label: str = "",
    draft_is_current: bool = False,
    updated_sections: tuple[str, ...] = (),
    examiner_summary: str = "",
    requested_changes: tuple[ActivityRequestedChange, ...] = (),
    claim_checks: tuple[ActivityClaimCheck, ...] = (),
    fact_check_items: tuple[str, ...] = (),
    deliverables: tuple[ActivityDeliverable, ...] = (),
) -> ActivityTimelineEvent:
    return ActivityTimelineEvent(
        event_id=event_id,
        kind=kind,
        sender_role=sender_role,
        recipient_role=recipient_role,
        sender_label=_ROLE_META[sender_role][0],
        recipient_label=_NODE_LABELS[recipient_role],
        title=_sanitize_student_text(title, max_chars=_MAX_TITLE_CHARS),
        summary=_sanitize_student_text(summary, max_chars=_MAX_TEXT_CHARS),
        timestamp=_sanitize_student_text(timestamp, max_chars=48),
        round_label=_sanitize_student_text(round_label, max_chars=40),
        review_round=review_round,
        status_label=_sanitize_student_text(status_label, max_chars=60),
        tone=tone,
        draft_match_label=_sanitize_student_text(draft_match_label, max_chars=80),
        draft_is_current=bool(draft_is_current),
        updated_sections=tuple(
            cleaned
            for s in updated_sections
            if (cleaned := _sanitize_student_text(s, max_chars=120))
        ),
        examiner_summary=_sanitize_student_text(examiner_summary, max_chars=_MAX_TEXT_CHARS),
        requested_changes=requested_changes,
        claim_checks=claim_checks,
        fact_check_items=tuple(
            cleaned
            for item in fact_check_items
            if (cleaned := _sanitize_student_text(item, max_chars=240))
        ),
        deliverables=deliverables,
    )


def _draft_title_and_summary(
    rev: int,
    updated_sections: tuple[str, ...],
) -> tuple[str, str]:
    if rev <= 1 or not updated_sections:
        return (
            f"Draft {rev} saved",
            "Saved a new version of your essay ready for automatic checks.",
        )
    if len(updated_sections) <= 3:
        joined = ", ".join(updated_sections)
    else:
        joined = f"{', '.join(updated_sections[:3])} and {len(updated_sections) - 3} more"
    return (
        f"Draft {rev} saved — updated {joined}",
        f"Updated {joined} based on the latest review and notes.",
    )


def build_activity_view(
    *,
    phase: str = "",
    latest_ir_sha256: str = "",
    revisions: Sequence[Mapping[str, Any] | object] = (),
    review_verdicts: Sequence[Mapping[str, Any] | object] = (),
    provenance_events: Sequence[Mapping[str, Any] | object] = (),
    plan_approved: bool = False,
    draft_approved: bool = False,
    is_compiled: bool = False,
    deliverables: Sequence[Mapping[str, Any] | object] = (),
    ui_language: str = "en",
) -> ActivityViewPayload:
    """Build a plain-English, float-free Progress & Review view payload."""
    lang = "en"
    if isinstance(ui_language, str) and ui_language.strip():
        cleaned_lang = _strip_control_and_bidi(ui_language).strip().lower()
        if cleaned_lang in ("en", "zh-hk", "zh-cn"):
            lang = cleaned_lang

    rev_meta, rev_by_sha, section_headings, updated_by_rev, indexed_latest_rev, indexed_sha = (
        _index_revisions(revisions)
    )
    resolved_latest_sha = _str(latest_ir_sha256).strip() or indexed_sha
    verified_deliverables = _coerce_deliverables(deliverables)

    verdict_maps: list[Mapping[str, Any]] = [
        m for raw in review_verdicts if (m := _as_mapping(raw)) is not None
    ]
    used_verdict_indices: set[int] = set()

    def _consume_verdict(target_sha: str) -> Mapping[str, Any] | None:
        if target_sha:
            for idx, vm in enumerate(verdict_maps):
                if idx in used_verdict_indices:
                    continue
                if _str(vm.get("ir_sha256")).strip() == target_sha:
                    used_verdict_indices.add(idx)
                    return vm
        for idx, vm in enumerate(verdict_maps):
            if idx in used_verdict_indices:
                continue
            used_verdict_indices.add(idx)
            return vm
        return None

    events: list[ActivityTimelineEvent] = []
    event_counter = 0
    review_round_count = 0
    seen_draft_revs: set[int] = set()
    blocker_revs: set[int] = set()
    blocker_shas: set[str] = set()
    passed_fc_revs: set[int] = set()
    saw_plan_approved = False
    saw_draft_approved = False
    saw_final_ready = False
    latest_draft_number = indexed_latest_rev
    last_revision_seen: int | None = None
    last_verdict_passed: bool | None = None
    last_verdict_is_current = False

    def _next_id(prefix: str) -> str:
        nonlocal event_counter
        event_counter += 1
        return f"{prefix}-{event_counter}"

    def _append_fact_check_passed(rev_num: int | None, timestamp: str) -> None:
        if rev_num is not None and rev_num in passed_fc_revs:
            return
        if rev_num is not None:
            passed_fc_revs.add(rev_num)
        label = (
            f"Automatic checks passed for Draft {rev_num} before Independent Review."
            if rev_num is not None
            else "Automatic checks passed before Independent Review."
        )
        events.append(
            _make_event(
                event_id=_next_id("fc-ok"),
                kind="fact_check_passed",
                sender_role="fact_check",
                recipient_role="reviewer",
                title="Fact Check passed",
                summary=label,
                timestamp=timestamp,
                status_label="Facts checked ✓",
                tone="ok",
                fact_check_items=("Quotes, page numbers, and references matched your saved PDFs.",),
            )
        )

    def _append_verdict(vm: Mapping[str, Any], *, fallback_ts: str = "") -> None:
        nonlocal review_round_count, last_verdict_passed, last_verdict_is_current
        verdict_sha = _str(vm.get("ir_sha256")).strip()
        ts = _sanitize_student_text(vm.get("created_at"), max_chars=48) or fallback_ts
        verdict_rev = rev_by_sha.get(verdict_sha) if verdict_sha else None
        if verdict_rev is None:
            verdict_rev = last_revision_seen

        # If this reviewed draft has no recorded blockers, show clean Fact Check -> Reviewer step.
        has_blocker_for_rev = (verdict_rev is not None and verdict_rev in blocker_revs) or (
            bool(verdict_sha) and verdict_sha in blocker_shas
        )
        if not has_blocker_for_rev:
            _append_fact_check_passed(verdict_rev, ts)

        review_round_count += 1
        passed = vm.get("passed") is True
        is_current = bool(
            resolved_latest_sha and verdict_sha and verdict_sha == resolved_latest_sha
        )
        last_verdict_passed = passed
        last_verdict_is_current = is_current

        match_label = (
            "Checked against your latest draft ✓" if is_current else "Updated since this check"
        )
        requested_changes = _build_requested_changes(vm, section_headings)
        claim_checks = _build_claim_checks(vm, section_headings)
        raw_summary = _sanitize_student_text(vm.get("examiner_summary"), max_chars=_MAX_TEXT_CHARS)
        if not raw_summary:
            raw_summary = (
                "The Independent Reviewer approved this draft with no blocking changes."
                if passed
                else "The Independent Reviewer sent feedback for the Writer to address."
            )

        round_label = f"Round {review_round_count}"
        if passed:
            sender_role: RoleId = "reviewer"
            recipient_role: FlowNodeId = "final"
            status_label = "Approved ✓"
            tone: Tone = "ok"
            title = f"{round_label} — Independent Reviewer approved your draft"
        else:
            sender_role = "reviewer"
            recipient_role = "writer"
            change_count = len(requested_changes)
            status_label = _plural_changes(change_count) if change_count > 0 else "Changes needed"
            tone = "warn"
            title = (
                f"{round_label} — {_plural_changes(change_count)}"
                if change_count > 0
                else f"{round_label} — Independent Reviewer requested revisions"
            )

        events.append(
            _make_event(
                event_id=_next_id("review"),
                kind="review_round",
                sender_role=sender_role,
                recipient_role=recipient_role,
                title=title,
                summary=raw_summary,
                timestamp=ts,
                round_label=round_label,
                review_round=review_round_count,
                status_label=status_label,
                tone=tone,
                draft_match_label=match_label,
                draft_is_current=is_current,
                examiner_summary=raw_summary,
                requested_changes=requested_changes,
                claim_checks=claim_checks,
            )
        )

    for raw_ev in provenance_events:
        ev = _as_mapping(raw_ev)
        if ev is None:
            continue
        ev_type = _str(ev.get("event_type")).strip()
        if not ev_type or ev_type in _IGNORED_EVENTS or ev_type.startswith("pending_tx_"):
            continue
        details = _as_mapping(ev.get("details")) or {}
        ts = _sanitize_student_text(ev.get("created_at"), max_chars=48)
        raw_ev_summary = _sanitize_student_text(ev.get("summary"), max_chars=_MAX_TEXT_CHARS)

        if ev_type == "plan_approved":
            saw_plan_approved = True
            events.append(
                _make_event(
                    event_id=_next_id("plan"),
                    kind="plan_approved",
                    sender_role="you",
                    recipient_role="writer",
                    title="You approved the essay plan",
                    summary="You gave the go-ahead for the Writer to start drafting.",
                    timestamp=ts,
                    status_label="Plan approved",
                    tone="ok",
                )
            )
        elif ev_type == "writing_sheet_imported":
            events.append(
                _make_event(
                    event_id=_next_id("note"),
                    kind="student_note",
                    sender_role="you",
                    recipient_role="writer",
                    title="You shared your writing notes",
                    summary=raw_ev_summary or "Your own notes and points were saved for drafting.",
                    timestamp=ts,
                    status_label="Notes added",
                    tone="info",
                )
            )
        elif ev_type == "writing_sheet_skipped":
            events.append(
                _make_event(
                    event_id=_next_id("note"),
                    kind="student_note",
                    sender_role="you",
                    recipient_role="writer",
                    title="You chose to skip the writing sheet",
                    summary="Moved straight to drafting with your approved essay plan.",
                    timestamp=ts,
                    status_label="Skipped",
                    tone="neutral",
                )
            )
        elif ev_type == "tutor_comments_imported":
            events.append(
                _make_event(
                    event_id=_next_id("note"),
                    kind="student_note",
                    sender_role="you",
                    recipient_role="writer",
                    title="You shared tutor feedback",
                    summary=raw_ev_summary or "Tutor comments were saved for the next revision.",
                    timestamp=ts,
                    status_label="Feedback added",
                    tone="info",
                )
            )
        elif ev_type == "file_uploaded":
            events.append(
                _make_event(
                    event_id=_next_id("note"),
                    kind="student_note",
                    sender_role="you",
                    recipient_role="writer",
                    title="You added a file",
                    summary=raw_ev_summary or "A new file was added to your essay folder.",
                    timestamp=ts,
                    status_label="File added",
                    tone="info",
                )
            )
        elif ev_type == "rolled_forward":
            events.append(
                _make_event(
                    event_id=_next_id("roll"),
                    kind="rolled_forward",
                    sender_role="you",
                    recipient_role="writer",
                    title="Started a new version from your previous draft",
                    summary=raw_ev_summary or "Created a fresh working version of your essay.",
                    timestamp=ts,
                    status_label="New version",
                    tone="info",
                )
            )
        elif ev_type == "manuscript_saved":
            rev_num = _nonneg_int(details.get("revision"))
            if rev_num is None:
                rev_sha = _str(details.get("ir_sha256")).strip()
                rev_num = rev_by_sha.get(rev_sha)
            if rev_num is None:
                rev_num = (last_revision_seen or 0) + 1
            if rev_num in seen_draft_revs:
                continue
            seen_draft_revs.add(rev_num)
            last_revision_seen = rev_num
            if latest_draft_number is None or rev_num > latest_draft_number:
                latest_draft_number = rev_num
            updated_secs = updated_by_rev.get(rev_num, ())
            title, summary = _draft_title_and_summary(rev_num, updated_secs)
            events.append(
                _make_event(
                    event_id=_next_id("draft"),
                    kind="draft_saved",
                    sender_role="writer",
                    recipient_role="fact_check",
                    title=title,
                    summary=summary,
                    timestamp=ts,
                    status_label=f"Draft {rev_num}",
                    tone="info",
                    updated_sections=updated_secs,
                )
            )
        elif ev_type == "gate_blockers":
            rev_num = _nonneg_int(details.get("revision"))
            ev_sha = _str(details.get("ir_sha256")).strip()
            if rev_num is not None:
                blocker_revs.add(rev_num)
            if ev_sha:
                blocker_shas.add(ev_sha)
            items = _build_fact_check_items(details)
            events.append(
                _make_event(
                    event_id=_next_id("fc-warn"),
                    kind="fact_check_issues",
                    sender_role="fact_check",
                    recipient_role="writer",
                    title="Fact Check found issues to fix",
                    summary=f"{len(items)} area{'s' if len(items) != 1 else ''} flagged before Independent Review.",
                    timestamp=ts,
                    status_label="Fixes needed",
                    tone="warn",
                    fact_check_items=items,
                )
            )
        elif ev_type == "review_verdict_saved":
            target_sha = _str(details.get("ir_sha256")).strip()
            vm = _consume_verdict(target_sha)
            if vm is not None:
                _append_verdict(vm, fallback_ts=ts)
        elif ev_type == "draft_approved_for_compile":
            saw_draft_approved = True
            events.append(
                _make_event(
                    event_id=_next_id("approve"),
                    kind="draft_approved",
                    sender_role="you",
                    recipient_role="writer",
                    title="You approved the final draft",
                    summary="You confirmed this draft is ready to export to Word.",
                    timestamp=ts,
                    status_label="Draft approved",
                    tone="ok",
                )
            )
        elif ev_type == "compiled":
            saw_final_ready = True
            compiled_delivs = verified_deliverables
            if not compiled_delivs:
                fallback_name = _sanitize_filename(details.get("docx_file"))
                if fallback_name:
                    compiled_delivs = (
                        ActivityDeliverable(
                            key="docx_path",
                            label=_DELIVERABLE_LABELS["docx_path"],
                            filename=fallback_name,
                            file_uri=None,
                        ),
                    )
            primary_name = compiled_delivs[0].filename if compiled_delivs else ""
            summary = (
                f"{primary_name} is ready in your essay folder."
                if primary_name
                else "Your final Word file is ready in your essay folder."
            )
            events.append(
                _make_event(
                    event_id=_next_id("final"),
                    kind="final_ready",
                    sender_role="reviewer",
                    recipient_role="final",
                    title="Final Word file ready",
                    summary=summary,
                    timestamp=ts,
                    status_label="Ready ✓",
                    tone="ok",
                    deliverables=compiled_delivs,
                )
            )

    # Synthesize missing draft events when DB has revisions without provenance logs.
    if not seen_draft_revs and rev_meta:
        for rev, _sha, ts in rev_meta:
            seen_draft_revs.add(rev)
            last_revision_seen = rev
            if latest_draft_number is None or rev > latest_draft_number:
                latest_draft_number = rev
            updated_secs = updated_by_rev.get(rev, ())
            title, summary = _draft_title_and_summary(rev, updated_secs)
            events.append(
                _make_event(
                    event_id=_next_id("draft"),
                    kind="draft_saved",
                    sender_role="writer",
                    recipient_role="fact_check",
                    title=title,
                    summary=summary,
                    timestamp=ts,
                    status_label=f"Draft {rev}",
                    tone="info",
                    updated_sections=updated_secs,
                )
            )

    # Append any review verdicts not matched to a provenance event.
    for idx, vm in enumerate(verdict_maps):
        if idx in used_verdict_indices:
            continue
        used_verdict_indices.add(idx)
        _append_verdict(vm)

    # Synthesize clean Fact Check passed step if essay reached review/compile/complete with no blockers.
    clean_phase = phase.strip().upper()
    if (
        clean_phase in ("VERIFY_AND_REVISE", "COMPILE", "COMPLETE")
        and latest_draft_number is not None
        and latest_draft_number not in blocker_revs
        and (not resolved_latest_sha or resolved_latest_sha not in blocker_shas)
        and latest_draft_number not in passed_fc_revs
        and review_round_count == 0
    ):
        _append_fact_check_passed(latest_draft_number, "")

    if plan_approved and not saw_plan_approved:
        events.insert(
            0,
            _make_event(
                event_id=_next_id("plan"),
                kind="plan_approved",
                sender_role="you",
                recipient_role="writer",
                title="You approved the essay plan",
                summary="You gave the go-ahead for the Writer to start drafting.",
                status_label="Plan approved",
                tone="ok",
            ),
        )

    if draft_approved and not saw_draft_approved:
        events.append(
            _make_event(
                event_id=_next_id("approve"),
                kind="draft_approved",
                sender_role="you",
                recipient_role="writer",
                title="You approved the final draft",
                summary="You confirmed this draft is ready to export to Word.",
                status_label="Draft approved",
                tone="ok",
            )
        )

    if is_compiled and not saw_final_ready:
        primary_name = verified_deliverables[0].filename if verified_deliverables else ""
        summary = (
            f"{primary_name} is ready in your essay folder."
            if primary_name
            else "Your final Word file is ready in your essay folder."
        )
        events.append(
            _make_event(
                event_id=_next_id("final"),
                kind="final_ready",
                sender_role="reviewer",
                recipient_role="final",
                title="Final Word file ready",
                summary=summary,
                status_label="Ready ✓",
                tone="ok",
                deliverables=verified_deliverables,
            )
        )

    # Final Word readiness summary.
    if is_compiled:
        primary_name = verified_deliverables[0].filename if verified_deliverables else ""
        readiness = FinalWordReadiness(
            is_ready=True,
            headline="Your final Word file is ready",
            detail=(
                f"{primary_name} is ready to open from your essay folder."
                if primary_name
                else "Your finished Word document has been saved in your essay folder."
            ),
            status_label="Ready ✓",
            tone="ok",
            deliverables=verified_deliverables,
        )
    elif draft_approved:
        readiness = FinalWordReadiness(
            is_ready=False,
            headline="Ready to build your final Word file",
            detail="You approved the final draft. Export it to Word whenever you are ready.",
            status_label="Ready to export",
            tone="info",
            deliverables=verified_deliverables,
        )
    elif last_verdict_passed is True and last_verdict_is_current:
        readiness = FinalWordReadiness(
            is_ready=False,
            headline="Waiting for your final approval",
            detail="The Independent Reviewer approved your latest draft. Look it over and approve when ready.",
            status_label="Needs approval",
            tone="info",
            deliverables=(),
        )
    elif last_verdict_passed is False and last_verdict_is_current:
        readiness = FinalWordReadiness(
            is_ready=False,
            headline="Revisions in progress",
            detail="The Independent Reviewer asked for changes before building the final Word file.",
            status_label="In review",
            tone="warn",
            deliverables=(),
        )
    elif latest_draft_number is not None:
        readiness = FinalWordReadiness(
            is_ready=False,
            headline="Draft in progress",
            detail="Finish automatic checks and independent review before your Word file is ready.",
            status_label="Drafting",
            tone="neutral",
            deliverables=(),
        )
    else:
        readiness = FinalWordReadiness(
            is_ready=False,
            headline="Not ready yet",
            detail="Your final Word file will appear here once your plan is approved, drafted, reviewed, and exported.",
            status_label="Not started",
            tone="neutral",
            deliverables=(),
        )

    # 5 horizontal flow edges.
    you_writer_ids = tuple(
        e.event_id for e in events if e.sender_role == "you" and e.recipient_role == "writer"
    )
    writer_fc_ids = tuple(e.event_id for e in events if e.kind == "draft_saved")
    fc_rev_ids = tuple(e.event_id for e in events if e.kind == "fact_check_passed")
    fc_warn_ids = tuple(e.event_id for e in events if e.kind == "fact_check_issues")
    rev_writer_events = [
        e for e in events if e.kind == "review_round" and e.recipient_role == "writer"
    ]
    rev_writer_ids = tuple(e.event_id for e in rev_writer_events)
    rev_final_ids = tuple(
        e.event_id
        for e in events
        if (e.kind == "review_round" and e.recipient_role == "final") or e.kind == "final_ready"
    )

    if plan_approved or saw_plan_approved:
        yw_label, yw_tone = "Plan approved", "ok"
    elif you_writer_ids:
        yw_label, yw_tone = "Notes shared", "info"
    else:
        yw_label, yw_tone = "Waiting for plan", "neutral"

    if latest_draft_number is not None:
        wf_label, wf_tone = f"Draft {latest_draft_number}", "info"
    else:
        wf_label, wf_tone = "Not drafted yet", "neutral"

    if fc_rev_ids:
        fr_label, fr_tone = "Facts checked ✓", "ok"
    elif fc_warn_ids:
        fr_label, fr_tone = "Fixes needed", "warn"
    else:
        fr_label, fr_tone = "Pending", "neutral"

    if rev_writer_events:
        latest_feedback = rev_writer_events[-1]
        rw_count = len(latest_feedback.requested_changes)
        rw_label = _plural_changes(rw_count) if rw_count > 0 else "Changes needed"
        rw_tone: Tone = "warn"
    else:
        rw_label, rw_tone = "No revisions yet", "neutral"

    if is_compiled:
        rf_label, rf_tone = "Final Word ready ✓", "ok"
    elif last_verdict_passed is True and last_verdict_is_current:
        rf_label, rf_tone = "Approved ✓", "ok"
    elif last_verdict_passed is False and last_verdict_is_current:
        rf_label, rf_tone = "Needs changes", "warn"
    elif review_round_count > 0:
        rf_label, rf_tone = "Review outdated", "warn"
    else:
        rf_label, rf_tone = "Waiting for review", "neutral"

    flow_edges = (
        ActivityFlowEdge(
            edge_id="you_to_writer",
            from_node="you",
            to_node="writer",
            label=yw_label,
            tone=yw_tone,  # type: ignore[arg-type]
            active=bool(you_writer_ids or plan_approved),
            event_ids=you_writer_ids,
        ),
        ActivityFlowEdge(
            edge_id="writer_to_fact_check",
            from_node="writer",
            to_node="fact_check",
            label=wf_label,
            tone=wf_tone,  # type: ignore[arg-type]
            active=bool(writer_fc_ids or latest_draft_number is not None),
            event_ids=writer_fc_ids,
        ),
        ActivityFlowEdge(
            edge_id="fact_check_to_reviewer",
            from_node="fact_check",
            to_node="reviewer",
            label=fr_label,
            tone=fr_tone,  # type: ignore[arg-type]
            active=bool(fc_rev_ids or fc_warn_ids),
            event_ids=fc_rev_ids + fc_warn_ids,
        ),
        ActivityFlowEdge(
            edge_id="reviewer_to_writer",
            from_node="reviewer",
            to_node="writer",
            label=rw_label,
            tone=rw_tone,
            active=bool(rev_writer_ids),
            event_ids=rev_writer_ids,
        ),
        ActivityFlowEdge(
            edge_id="reviewer_to_final",
            from_node="reviewer",
            to_node="final",
            label=rf_label,
            tone=rf_tone,  # type: ignore[arg-type]
            active=bool(rev_final_ids or is_compiled),
            event_ids=rev_final_ids,
        ),
    )

    # 4 role cards.
    counts_by_role: dict[RoleId, int] = {r: 0 for r in _ROLE_ORDER}
    for e in events:
        counts_by_role[e.sender_role] += 1

    def _role_status(role: RoleId) -> tuple[str, Tone]:
        if role == "you":
            if draft_approved or saw_draft_approved:
                return "Draft approved", "ok"
            if plan_approved or saw_plan_approved:
                return "Plan approved", "ok"
            if counts_by_role["you"] > 0:
                return "Notes added", "info"
            return "Ready to approve", "neutral"
        if role == "writer":
            if latest_draft_number is not None:
                return f"Draft {latest_draft_number} saved", "info"
            return "Waiting for plan", "neutral"
        if role == "fact_check":
            if fc_rev_ids:
                return "Facts checked ✓", "ok"
            if fc_warn_ids:
                return "Issues found", "warn"
            return "Waiting for draft", "neutral"
        # reviewer
        if last_verdict_passed is True and last_verdict_is_current:
            return "Approved ✓", "ok"
        if last_verdict_passed is False and last_verdict_is_current:
            return "Sent feedback", "warn"
        if review_round_count > 0:
            return "Earlier review", "warn"
        return "Waiting for checks", "neutral"

    roles: list[ActivityRoleSummary] = []
    for role_id in _ROLE_ORDER:
        label, desc, badge = _ROLE_META[role_id]
        st_label, st_tone = _role_status(role_id)
        roles.append(
            ActivityRoleSummary(
                role_id=role_id,
                label=label,
                description=desc,
                badge=badge,
                status_label=st_label,
                tone=st_tone,
                step_count=counts_by_role[role_id],
            )
        )

    empty_reason: str | None = None
    if not events:
        empty_reason = (
            "No activity saved yet. Approve your essay plan to see drafting, "
            "automatic checks, and independent review appear here."
        )

    return ActivityViewPayload(
        schema_version=ACTIVITY_VIEW_SCHEMA_VERSION,
        ui_language=lang,
        roles=tuple(roles),
        flow_edges=flow_edges,
        events=tuple(events),
        readiness=readiness,
        latest_draft_number=latest_draft_number,
        review_round_count=review_round_count,
        empty_reason=empty_reason,
    )
