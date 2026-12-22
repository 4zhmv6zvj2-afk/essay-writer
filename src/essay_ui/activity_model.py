"""Pure, zero-I/O view-model builder for the Progress & Review companion tab.

Strictly stdlib-only and independent of ``sources_model.py`` so ``essay_ui`` stays
a cycle-free DAG with zero filesystem, SQLite, or network imports.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, fields
from typing import Any, Final, Literal

from essay_ui.activity_text import (
    MAX_TEXT_CHARS as _MAX_TEXT_CHARS,
)
from essay_ui.activity_text import (
    MAX_TITLE_CHARS as _MAX_TITLE_CHARS,
)
from essay_ui.activity_text import (
    humanize_blocker_code as _humanize_blocker_code,
)
from essay_ui.activity_text import (
    prettify_section_id as _prettify_section_id,
)
from essay_ui.activity_text import (
    sanitize_filename as _sanitize_filename,
)
from essay_ui.activity_text import (
    sanitize_student_text as _sanitize_student_text,
)
from essay_ui.activity_text import (
    strip_control_and_bidi as _strip_control_and_bidi,
)
from essay_ui.activity_text import (
    validate_docx_file_uri as _validate_docx_file_uri,
)

ACTIVITY_VIEW_SCHEMA_VERSION: Final[int] = 1

RoleId = Literal["you", "writer", "fact_check", "reviewer"]
FlowNodeId = Literal["you", "writer", "fact_check", "reviewer", "final"]
Tone = Literal["neutral", "info", "ok", "warn", "danger"]
ChangeSeverity = Literal["blocker", "advisory"]
ClaimCheckStatus = Literal["Supported", "Advisory", "Needs revision"]

_MAX_FACT_CHECK_ITEMS: Final[int] = 12
_MAX_CHANGES: Final[int] = 40
_MAX_CLAIM_CHECKS: Final[int] = 40

_ROLE_ORDER: Final[tuple[RoleId, ...]] = ("you", "writer", "fact_check", "reviewer")
_ROLE_META: Final[dict[RoleId, tuple[str, str, str]]] = {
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
_SIMPLE_YOU_EVENTS: Final[dict[str, tuple[str, str, str, str, Tone]]] = {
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


def _as_mapping(value: object) -> Mapping[str, Any] | None:
    if isinstance(value, Mapping):
        return value
    to_dict = getattr(value, "to_dict", None)
    mapped = to_dict() if callable(to_dict) else None
    return mapped if isinstance(mapped, Mapping) else None


def _as_seq(value: object) -> Sequence[Any]:
    return () if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) else value


def _str(value: object, default: str = "") -> str:
    return value if isinstance(value, str) else default


def _nonneg_int(value: object) -> int | None:
    return value if not isinstance(value, bool) and isinstance(value, int) and value >= 0 else None


def _plural_changes(count: int) -> str:
    return "1 change requested" if count == 1 else f"{count} changes requested"


def _to_dict(obj: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for f in fields(obj):
        val = getattr(obj, f.name)
        if isinstance(val, tuple):
            out[f.name] = [_to_dict(x) if hasattr(x, "__dataclass_fields__") else x for x in val]
        elif hasattr(val, "__dataclass_fields__"):
            out[f.name] = _to_dict(val)
        else:
            out[f.name] = val
    return out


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
        return _to_dict(self)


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
        return _to_dict(self)


@dataclass(frozen=True)
class ActivityRequestedChange:
    section_label: str
    reason: str
    excerpt: str
    suggested_action: str
    severity: ChangeSeverity = "blocker"

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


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
        return _to_dict(self)


@dataclass(frozen=True)
class ActivityDeliverable:
    key: str
    label: str
    filename: str
    file_uri: str | None

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class ActivityTimelineEvent:
    event_id: str
    kind: str
    sender_role: RoleId
    recipient_role: FlowNodeId
    sender_label: str
    recipient_label: str
    title: str
    summary: str = ""
    timestamp: str = ""
    round_label: str = ""
    review_round: int | None = None
    status_label: str = ""
    tone: Tone = "neutral"
    draft_match_label: str = ""
    draft_is_current: bool = False
    updated_sections: tuple[str, ...] = ()
    examiner_summary: str = ""
    requested_changes: tuple[ActivityRequestedChange, ...] = ()
    claim_checks: tuple[ActivityClaimCheck, ...] = ()
    fact_check_items: tuple[str, ...] = ()
    deliverables: tuple[ActivityDeliverable, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class FinalWordReadiness:
    is_ready: bool
    headline: str
    detail: str
    status_label: str
    tone: Tone
    deliverables: tuple[ActivityDeliverable, ...]

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


_PLAN_CHECK_LABELS: Final[dict[str, tuple[str, Tone]]] = {
    "supports_claim": ("Supported", "ok"),
    "partial_or_weak": ("Partial match", "warn"),
    "weak_or_tangential": ("Partial match", "warn"),
    "not_addressed": ("Not covered", "warn"),
    "contradicts_claim": ("Contradicts paper", "danger"),
}
_DRAFT_CHECK_LABELS: Final[dict[str, tuple[str, Tone]]] = {
    "supported": ("Supported", "ok"),
    "overclaims": ("Goes further than paper", "warn"),
    "contradicted": ("Contradicts paper", "danger"),
    "not_addressed": ("Not covered", "warn"),
    "uncertain": ("Needs a closer look", "neutral"),
}
_CHECK_STAGE_TITLES: Final[dict[str, str]] = {
    "plan_check": "Plan check",
    "claim_check": "Claim check",
    "pdf_page_check": "PDF page check",
}
_MAX_CHECK_ITEMS: Final[int] = 40
_MAX_CHECK_COUNT: Final[int] = 10_000


def _strict_nonneg_int(val: object) -> int | None:
    if type(val) is int and 0 <= val <= _MAX_CHECK_COUNT:
        return val
    return None


@dataclass(frozen=True)
class DecisionCheckPill:
    label: str
    count: int
    tone: Tone

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class DecisionCheckItem:
    status_label: str
    tone: Tone
    source_label: str
    claim_text: str
    source_quote: str
    section_label: str = ""

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class DecisionCheckStageSummary:
    stage_id: Literal["plan_check", "claim_check", "pdf_page_check"]
    title: str
    checked_count: int | None
    issue_count: int
    pills: tuple[DecisionCheckPill, ...]
    items: tuple[DecisionCheckItem, ...]

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class DecisionChecksSummary:
    papers_ranked: int | None = None
    plan_check: DecisionCheckStageSummary | None = None
    claim_check: DecisionCheckStageSummary | None = None
    pdf_page_check: DecisionCheckStageSummary | None = None
    used_local_backup: bool = False
    verified_pdf_count: int = 0
    cited_count: int = 0
    quote_count: int = 0
    missing_pdf_count: int = 0
    retracted_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


_MAX_CHECK_PILLS: Final[int] = 8


def _has_float_value(val: object, *, max_depth: int = 32) -> bool:
    stack: list[tuple[object, int]] = [(val, 0)]
    while stack:
        cur, depth = stack.pop()
        if isinstance(cur, float):
            return True
        if isinstance(cur, Mapping):
            if depth >= max_depth:
                return True
            for k, v in cur.items():
                stack.append((k, depth + 1))
                stack.append((v, depth + 1))
        elif isinstance(cur, (list, tuple, set, frozenset)):
            if depth >= max_depth:
                return True
            for item in cur:
                stack.append((item, depth + 1))
    return False


def _coerce_check_stage(
    raw: object,
    stage_id: Literal["plan_check", "claim_check", "pdf_page_check"],
) -> DecisionCheckStageSummary | None:
    if raw is None or _has_float_value(raw):
        return None
    if isinstance(raw, DecisionCheckStageSummary):
        if raw.stage_id != stage_id:
            return None
        raw = raw.to_dict()
        if _has_float_value(raw):
            return None
    if not isinstance(raw, Mapping):
        return None
    label_map = _PLAN_CHECK_LABELS if stage_id == "plan_check" else _DRAFT_CHECK_LABELS
    allowed_labels = {lbl for lbl, _t in label_map.values()}
    pills_out: list[DecisionCheckPill] = []
    counts_by_label: dict[str, tuple[int, Tone]] = {}
    items_out: list[DecisionCheckItem] = []

    for raw_item in _as_seq(raw.get("items")):
        if len(items_out) >= _MAX_CHECK_ITEMS:
            break
        im = _as_mapping(raw_item)
        if im is None or _has_float_value(im):
            continue
        raw_lbl = _str(im.get("status_label") or im.get("label") or im.get("verdict")).strip()
        if raw_lbl in label_map:
            status_lbl, tone = label_map[raw_lbl]
        elif raw_lbl in allowed_labels:
            status_lbl = raw_lbl
            tone = next(t for lbl, t in label_map.values() if lbl == raw_lbl)
        else:
            continue
        items_out.append(
            DecisionCheckItem(
                status_label=status_lbl,
                tone=tone,
                source_label=_sanitize_student_text(im.get("source_label"), max_chars=80),
                claim_text=_sanitize_student_text(im.get("claim_text"), max_chars=360),
                source_quote=_sanitize_student_text(im.get("source_quote"), max_chars=360),
                section_label=_sanitize_student_text(im.get("section_label"), max_chars=120),
            )
        )
        prev_cnt, _prev_tone = counts_by_label.get(status_lbl, (0, tone))
        counts_by_label[status_lbl] = (min(prev_cnt + 1, _MAX_CHECK_COUNT), tone)

    raw_counts = _as_mapping(raw.get("counts"))
    if raw_counts is not None and not counts_by_label:
        for k, v in raw_counts.items():
            cnt = _strict_nonneg_int(v)
            if cnt is None or cnt <= 0 or not isinstance(k, str):
                continue
            if k in label_map:
                lbl, tone = label_map[k]
            elif k in allowed_labels:
                lbl = k
                tone = next(t for lb, t in label_map.values() if lb == k)
            else:
                continue
            prev_cnt, _ = counts_by_label.get(lbl, (0, tone))
            counts_by_label[lbl] = (min(prev_cnt + cnt, _MAX_CHECK_COUNT), tone)
    elif not counts_by_label:
        for idx, raw_pill in enumerate(_as_seq(raw.get("pills"))):
            if idx >= _MAX_CHECK_PILLS:
                break
            pm = _as_mapping(raw_pill)
            if pm is None or _has_float_value(pm):
                continue
            cnt = _strict_nonneg_int(pm.get("count"))
            pill_label = pm.get("label")
            if (
                cnt is None
                or cnt <= 0
                or not isinstance(pill_label, str)
                or pill_label not in allowed_labels
            ):
                continue
            tone = next(t for lb, t in label_map.values() if lb == pill_label)
            prev_cnt, _ = counts_by_label.get(pill_label, (0, tone))
            counts_by_label[pill_label] = (min(prev_cnt + cnt, _MAX_CHECK_COUNT), tone)

    for lbl, tone in dict.fromkeys(label_map.values()):
        if len(pills_out) >= _MAX_CHECK_PILLS:
            break
        if lbl in counts_by_label:
            pills_out.append(DecisionCheckPill(lbl, counts_by_label[lbl][0], tone))

    if not items_out and not pills_out:
        return None
    total = min(sum(p.count for p in pills_out), _MAX_CHECK_COUNT)
    issue_count = min(
        sum(p.count for p in pills_out if p.tone in ("warn", "danger")),
        _MAX_CHECK_COUNT,
    )
    checked_count = _strict_nonneg_int(raw.get("checked_count"))
    return DecisionCheckStageSummary(
        stage_id=stage_id,
        title=_CHECK_STAGE_TITLES[stage_id],
        checked_count=checked_count if checked_count is not None and checked_count > 0 else total,
        issue_count=issue_count,
        pills=tuple(pills_out),
        items=tuple(items_out),
    )


def _coerce_decision_checks(raw: object) -> DecisionChecksSummary | None:
    if raw is None or _has_float_value(raw):
        return None
    if isinstance(raw, DecisionChecksSummary):
        if _has_float_value(raw.to_dict()):
            return None
        raw_ranked: object = raw.papers_ranked
        raw_plan: object = raw.plan_check
        raw_claim: object = raw.claim_check
        raw_visual: object = raw.pdf_page_check
        used_local_backup = raw.used_local_backup is True
        verified_pdf_count: object = raw.verified_pdf_count
        cited_count: object = raw.cited_count
        quote_count: object = raw.quote_count
        missing_pdf_count: object = raw.missing_pdf_count
        retracted_count: object = raw.retracted_count
    elif isinstance(raw, Mapping):
        raw_ranked = raw.get("papers_ranked")
        raw_plan = raw.get("plan_check")
        raw_claim = raw.get("claim_check")
        raw_visual = raw.get("pdf_page_check")
        used_local_backup = raw.get("used_local_backup") is True
        verified_pdf_count = raw.get("verified_pdf_count")
        cited_count = raw.get("cited_count")
        quote_count = raw.get("quote_count")
        missing_pdf_count = raw.get("missing_pdf_count")
        retracted_count = raw.get("retracted_count")
    else:
        return None
    papers_ranked = _strict_nonneg_int(raw_ranked)
    if papers_ranked == 0:
        papers_ranked = None
    return DecisionChecksSummary(
        papers_ranked=papers_ranked,
        plan_check=_coerce_check_stage(raw_plan, "plan_check"),
        claim_check=_coerce_check_stage(raw_claim, "claim_check"),
        pdf_page_check=_coerce_check_stage(raw_visual, "pdf_page_check"),
        used_local_backup=used_local_backup,
        verified_pdf_count=_strict_nonneg_int(verified_pdf_count) or 0,
        cited_count=_strict_nonneg_int(cited_count) or 0,
        quote_count=_strict_nonneg_int(quote_count) or 0,
        missing_pdf_count=_strict_nonneg_int(missing_pdf_count) or 0,
        retracted_count=_strict_nonneg_int(retracted_count) or 0,
    )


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
    decision_checks: DecisionChecksSummary | None = None

    def to_dict(self) -> dict[str, Any]:
        return _to_dict(self)


@dataclass(frozen=True)
class _RevisionIndex:
    meta: list[tuple[int, str, str]]
    rev_by_sha: dict[str, int]
    section_headings: dict[str, str]
    updated_by_rev: dict[int, tuple[str, ...]]
    latest_rev: int | None
    latest_sha: str


def _section_fingerprint(sec: Mapping[str, Any]) -> str:
    parts = [_str(sec.get("heading")).strip()]
    for raw_para in _as_seq(sec.get("paragraphs")):
        for raw_unit in _as_seq(raw_para):
            if (unit := _as_mapping(raw_unit)) is not None:
                parts.append(_str(unit.get("text")).strip())
    for raw_vis in _as_seq(sec.get("visuals")):
        if (vis := _as_mapping(raw_vis)) is not None:
            parts.extend(_str(vis.get(k)).strip() for k in ("label", "caption", "source_note"))
    return "\n".join(parts)


def _index_revisions(revisions: Sequence[Mapping[str, Any] | object]) -> _RevisionIndex:
    entries = sorted(
        (
            (
                rev,
                _str(m.get("ir_sha256")).strip(),
                _sanitize_student_text(m.get("created_at"), max_chars=48),
                m,
            )
            for raw in revisions
            if (m := _as_mapping(raw)) is not None
            and (rev := _nonneg_int(m.get("revision"))) is not None
        ),
        key=lambda item: item[0],
    )
    meta: list[tuple[int, str, str]] = []
    rev_by_sha: dict[str, int] = {}
    headings: dict[str, str] = {}
    updated_by_rev: dict[int, tuple[str, ...]] = {}
    prev_fp: dict[str, str] | None = None
    for rev, sha, ts, m in entries:
        meta.append((rev, sha, ts))
        if sha:
            rev_by_sha[sha] = rev
        curr_fp: dict[str, str] = {}
        order: list[str] = []
        for raw_sec in _as_seq(m.get("sections")):
            if (sec := _as_mapping(raw_sec)) is None:
                continue
            sid = _str(sec.get("section_id")).strip()
            heading = _sanitize_student_text(sec.get("heading"), max_chars=120)
            if sid:
                order.append(sid)
                if heading:
                    headings[sid] = heading
                curr_fp[sid] = _section_fingerprint(sec)
        changed: list[str] = []
        if prev_fp is not None:
            for sid in order:
                if prev_fp.get(sid) != curr_fp.get(sid):
                    label = headings.get(sid) or _prettify_section_id(sid)
                    if label not in changed:
                        changed.append(label)
            if not changed:
                for raw_diff in _as_seq(m.get("student_revision_log")):
                    diff = _as_mapping(raw_diff)
                    if diff is not None and _nonneg_int(diff.get("revision")) == rev:
                        if sid := _str(diff.get("section_id")).strip():
                            label = headings.get(sid) or _prettify_section_id(sid)
                            if label not in changed:
                                changed.append(label)
        updated_by_rev[rev] = tuple(changed)
        prev_fp = curr_fp
    return _RevisionIndex(
        meta,
        rev_by_sha,
        headings,
        updated_by_rev,
        meta[-1][0] if meta else None,
        meta[-1][1] if meta else "",
    )


def _coerce_deliverables(
    raw_deliverables: Sequence[Mapping[str, Any] | object],
) -> tuple[ActivityDeliverable, ...]:
    out: list[ActivityDeliverable] = []
    seen: set[str] = set()
    for raw in raw_deliverables:
        m = _as_mapping(raw)
        key = _str(m.get("key")).strip() if m is not None else ""
        filename = _sanitize_filename(m.get("filename")) if m is not None else ""
        if m is None or key not in _DELIVERABLE_LABELS or key in seen or not filename:
            continue
        seen.add(key)
        out.append(
            ActivityDeliverable(
                key, _DELIVERABLE_LABELS[key], filename, _validate_docx_file_uri(m.get("file_uri"))
            )
        )
    return tuple(out)


def _section_label(section_id: str, headings: Mapping[str, str]) -> str:
    cleaned = section_id.strip()
    return headings[cleaned] if cleaned in headings else _prettify_section_id(cleaned)


def _build_requested_changes(
    verdict_map: Mapping[str, Any], headings: Mapping[str, str]
) -> tuple[ActivityRequestedChange, ...]:
    changes: list[ActivityRequestedChange] = []
    covered: set[tuple[str, str]] = set()
    for raw in _as_seq(verdict_map.get("revision_tickets")):
        if (t := _as_mapping(raw)) is None:
            continue
        sec_id, sent_id = _str(t.get("section_id")).strip(), _str(t.get("sentence_id")).strip()
        excerpt = _sanitize_student_text(t.get("excerpt"), max_chars=260)
        reason = _sanitize_student_text(t.get("reason"), max_chars=360)
        action = _sanitize_student_text(t.get("suggested_action"), max_chars=360)
        if not reason and not action:
            continue
        changes.append(
            ActivityRequestedChange(
                _section_label(sec_id, headings),
                reason or "Please update this part of the draft.",
                excerpt,
                action,
            )
        )
        if sec_id:
            if sent_id:
                covered.add((sec_id, sent_id))
            if excerpt:
                covered.add((sec_id, excerpt.lower()))
        if len(changes) >= _MAX_CHANGES:
            return tuple(changes)
    for raw in _as_seq(verdict_map.get("craft_findings")):
        f = _as_mapping(raw)
        if f is None or _str(f.get("severity")).strip() != "blocker":
            continue
        sec_id, sent_id = _str(f.get("section_id")).strip(), _str(f.get("sentence_id")).strip()
        excerpt = _sanitize_student_text(f.get("excerpt"), max_chars=260)
        if sec_id and (
            (sent_id and (sec_id, sent_id) in covered)
            or (excerpt and (sec_id, excerpt.lower()) in covered)
        ):
            continue
        reason = _sanitize_student_text(f.get("message"), max_chars=360)
        action = _sanitize_student_text(f.get("remediation"), max_chars=360)
        if not reason and not action:
            continue
        changes.append(
            ActivityRequestedChange(
                _section_label(sec_id, headings),
                reason or "Please revise this section before final approval.",
                excerpt,
                action,
            )
        )
        if len(changes) >= _MAX_CHANGES:
            break
    return tuple(changes)


def _build_claim_checks(
    verdict_map: Mapping[str, Any], headings: Mapping[str, str]
) -> tuple[ActivityClaimCheck, ...]:
    checks: list[ActivityClaimCheck] = []
    for raw in _as_seq(verdict_map.get("claim_support_notes")):
        if (n := _as_mapping(raw)) is None:
            continue
        fix = _sanitize_student_text(n.get("suggested_fix"), max_chars=300)
        sev: ChangeSeverity = (
            "blocker" if _str(n.get("severity")).strip() == "blocker" else "advisory"
        )
        status: ClaimCheckStatus = (
            "Needs revision" if sev == "blocker" else ("Advisory" if fix else "Supported")
        )
        checks.append(
            ActivityClaimCheck(
                _section_label(_str(n.get("section_id")), headings),
                _sanitize_student_text(n.get("source_id"), max_chars=24),
                status,
                _sanitize_student_text(n.get("essay_claim"), max_chars=300),
                _sanitize_student_text(n.get("source_says"), max_chars=300),
                fix,
                sev,
            )
        )
        if len(checks) >= _MAX_CLAIM_CHECKS:
            break
    return tuple(checks)


def _build_fact_check_items(details: Mapping[str, Any]) -> tuple[str, ...]:
    sources: list[object] = list(_as_seq(details.get("blocker_codes")))
    if (counts := _as_mapping(details.get("blocker_code_counts"))) is not None:
        sources.extend(counts.keys())
    items: list[str] = []
    for code in sources:
        if isinstance(code, str) and code.strip():
            human = _humanize_blocker_code(code)
            if human not in items:
                items.append(human)
        if len(items) >= _MAX_FACT_CHECK_ITEMS:
            break
    return tuple(items) or ("Some quotes, page numbers, or brief requirements need checking.",)


def _draft_title_and_summary(rev: int, updated_sections: tuple[str, ...]) -> tuple[str, str]:
    if rev <= 1 or not updated_sections:
        return (
            f"Draft {rev} saved",
            "Saved a new version of your essay ready for automatic checks.",
        )
    joined = (
        ", ".join(updated_sections)
        if len(updated_sections) <= 3
        else f"{', '.join(updated_sections[:3])} and {len(updated_sections) - 3} more"
    )
    return (
        f"Draft {rev} saved — updated {joined}",
        f"Updated {joined} based on the latest review and notes.",
    )


class _TimelineAssembler:
    """Builds chronological plain-English events from revisions, verdicts, and provenance."""

    def __init__(
        self,
        rev_index: _RevisionIndex,
        latest_sha: str,
        verdict_maps: list[Mapping[str, Any]],
        deliverables: tuple[ActivityDeliverable, ...],
    ) -> None:
        self.rev_index = rev_index
        self.latest_sha = latest_sha
        self.verdict_maps = verdict_maps
        self.deliverables = deliverables
        self.used_verdicts: set[int] = set()
        self.events: list[ActivityTimelineEvent] = []
        self._counter = 0
        self.review_round_count = 0
        self.seen_draft_revs: set[int] = set()
        self.blocker_revs: set[int] = set()
        self.blocker_shas: set[str] = set()
        self.passed_fc_revs: set[int] = set()
        self.saw_plan_approved = False
        self.saw_draft_approved = False
        self.saw_final_ready = False
        self.latest_draft_number = rev_index.latest_rev
        self.last_revision_seen: int | None = None
        self.last_verdict_passed: bool | None = None
        self.last_verdict_is_current = False

    def _emit(
        self,
        prefix: str,
        kind: str,
        sender: RoleId,
        recipient: FlowNodeId,
        title: str,
        *,
        prepend: bool = False,
        **kwargs: Any,
    ) -> None:
        self._counter += 1
        for key, cap in (
            ("summary", _MAX_TEXT_CHARS),
            ("examiner_summary", _MAX_TEXT_CHARS),
            ("timestamp", 48),
            ("round_label", 40),
            ("status_label", 60),
            ("draft_match_label", 80),
        ):
            if key in kwargs:
                kwargs[key] = _sanitize_student_text(kwargs[key], max_chars=cap)
        if "updated_sections" in kwargs:
            kwargs["updated_sections"] = tuple(
                c
                for s in kwargs["updated_sections"]
                if (c := _sanitize_student_text(s, max_chars=120))
            )
        if "fact_check_items" in kwargs:
            kwargs["fact_check_items"] = tuple(
                c
                for s in kwargs["fact_check_items"]
                if (c := _sanitize_student_text(s, max_chars=240))
            )
        ev = ActivityTimelineEvent(
            f"{prefix}-{self._counter}",
            kind,
            sender,
            recipient,
            _ROLE_META[sender][0],
            _NODE_LABELS[recipient],
            _sanitize_student_text(title, max_chars=_MAX_TITLE_CHARS),
            **kwargs,
        )
        self.events.insert(0, ev) if prepend else self.events.append(ev)

    def _consume_verdict(self, target_sha: str) -> Mapping[str, Any] | None:
        if target_sha:
            for idx, vm in enumerate(self.verdict_maps):
                if (
                    idx not in self.used_verdicts
                    and _str(vm.get("ir_sha256")).strip() == target_sha
                ):
                    self.used_verdicts.add(idx)
                    return vm
            # Never bind an unmatched SHA (e.g. truncated tail window) to a different verdict.
            return None
        for idx, vm in enumerate(self.verdict_maps):
            if idx not in self.used_verdicts:
                self.used_verdicts.add(idx)
                return vm
        return None

    def append_fact_check_passed(self, rev_num: int | None, timestamp: str) -> None:
        if rev_num is not None:
            if rev_num in self.passed_fc_revs:
                return
            self.passed_fc_revs.add(rev_num)
        summary = (
            f"Automatic checks passed for Draft {rev_num} before Independent Review."
            if rev_num is not None
            else "Automatic checks passed before Independent Review."
        )
        self._emit(
            "fc-ok",
            "fact_check_passed",
            "fact_check",
            "reviewer",
            "Fact Check passed",
            summary=summary,
            timestamp=timestamp,
            status_label="Facts checked ✓",
            tone="ok",
            fact_check_items=("Quotes, page numbers, and references matched your saved PDFs.",),
        )

    def append_verdict(self, vm: Mapping[str, Any], *, fallback_ts: str = "") -> None:
        verdict_sha = _str(vm.get("ir_sha256")).strip()
        ts = _sanitize_student_text(vm.get("created_at"), max_chars=48) or fallback_ts
        verdict_rev = self.rev_index.rev_by_sha.get(verdict_sha) if verdict_sha else None
        if verdict_rev is None:
            verdict_rev = self.last_revision_seen
        has_blocker = (verdict_rev is not None and verdict_rev in self.blocker_revs) or (
            bool(verdict_sha) and verdict_sha in self.blocker_shas
        )
        if not has_blocker:
            self.append_fact_check_passed(verdict_rev, ts)

        self.review_round_count += 1
        passed = vm.get("passed") is True
        is_current = bool(self.latest_sha and verdict_sha and verdict_sha == self.latest_sha)
        self.last_verdict_passed, self.last_verdict_is_current = passed, is_current
        changes = _build_requested_changes(vm, self.rev_index.section_headings)
        checks = _build_claim_checks(vm, self.rev_index.section_headings)
        summary = _sanitize_student_text(vm.get("examiner_summary"), max_chars=_MAX_TEXT_CHARS) or (
            "The Independent Reviewer approved this draft with no blocking changes."
            if passed
            else "The Independent Reviewer sent feedback for the Writer to address."
        )
        round_label = f"Round {self.review_round_count}"
        if passed:
            recipient: FlowNodeId = "final"
            status_label = "Approved ✓" if is_current else "Approved (earlier draft)"
            tone: Tone = "ok" if is_current else "warn"
            title = f"{round_label} — {'Independent Reviewer approved your draft' if is_current else 'Approved (earlier draft)'}"
        else:
            recipient = "writer"
            status_label = _plural_changes(len(changes)) if changes else "Changes needed"
            tone = "warn"
            title = f"{round_label} — {_plural_changes(len(changes)) if changes else 'Independent Reviewer requested revisions'}"
        self._emit(
            "review",
            "review_round",
            "reviewer",
            recipient,
            title,
            summary=summary,
            timestamp=ts,
            round_label=round_label,
            review_round=self.review_round_count,
            status_label=status_label,
            tone=tone,
            draft_match_label="Checked against your latest draft ✓"
            if is_current
            else "Updated since this check",
            draft_is_current=is_current,
            examiner_summary=summary,
            requested_changes=changes,
            claim_checks=checks,
        )

    def _append_draft_event(self, rev_num: int, ts: str) -> None:
        if rev_num in self.seen_draft_revs:
            return
        self.seen_draft_revs.add(rev_num)
        self.last_revision_seen = rev_num
        if self.latest_draft_number is None or rev_num > self.latest_draft_number:
            self.latest_draft_number = rev_num
        updated = self.rev_index.updated_by_rev.get(rev_num, ())
        title, summary = _draft_title_and_summary(rev_num, updated)
        self._emit(
            "draft",
            "draft_saved",
            "writer",
            "fact_check",
            title,
            summary=summary,
            timestamp=ts,
            status_label=f"Draft {rev_num}",
            tone="info",
            updated_sections=updated,
        )

    def _emit_final_ready(self, delivs: tuple[ActivityDeliverable, ...], ts: str = "") -> None:
        self.saw_final_ready = True
        primary = delivs[0].filename if delivs else ""
        self._emit(
            "final",
            "final_ready",
            "reviewer",
            "final",
            "Final Word file ready",
            summary=f"{primary} is ready in your essay folder."
            if primary
            else "Your final Word file is ready in your essay folder.",
            timestamp=ts,
            status_label="Ready ✓",
            tone="ok",
            deliverables=delivs,
        )

    def process_provenance(self, provenance_events: Sequence[Mapping[str, Any] | object]) -> None:
        for raw_ev in provenance_events:
            if (ev := _as_mapping(raw_ev)) is None:
                continue
            ev_type = _str(ev.get("event_type")).strip()
            if not ev_type or ev_type in _IGNORED_EVENTS or ev_type.startswith("pending_tx_"):
                continue
            details = _as_mapping(ev.get("details")) or {}
            ts = _sanitize_student_text(ev.get("created_at"), max_chars=48)
            raw_summary = _sanitize_student_text(ev.get("summary"), max_chars=_MAX_TEXT_CHARS)
            if ev_type == "plan_approved":
                self.saw_plan_approved = True
                self._emit(
                    "plan",
                    "plan_approved",
                    "you",
                    "writer",
                    "You approved the essay plan",
                    summary="You gave the go-ahead for the Writer to start drafting.",
                    timestamp=ts,
                    status_label="Plan approved",
                    tone="ok",
                )
            elif ev_type in _SIMPLE_YOU_EVENTS:
                prefix, title, fallback, status_label, tone = _SIMPLE_YOU_EVENTS[ev_type]
                self._emit(
                    prefix,
                    "rolled_forward" if ev_type == "rolled_forward" else "student_note",
                    "you",
                    "writer",
                    title,
                    summary=fallback
                    if ev_type == "writing_sheet_skipped"
                    else (raw_summary or fallback),
                    timestamp=ts,
                    status_label=status_label,
                    tone=tone,
                )
            elif ev_type == "manuscript_saved":
                rev_num = _nonneg_int(details.get("revision")) or self.rev_index.rev_by_sha.get(
                    _str(details.get("ir_sha256")).strip()
                )
                self._append_draft_event(
                    rev_num if rev_num is not None else (self.last_revision_seen or 0) + 1, ts
                )
            elif ev_type == "gate_blockers":
                if (rev_num := _nonneg_int(details.get("revision"))) is not None:
                    self.blocker_revs.add(rev_num)
                if ev_sha := _str(details.get("ir_sha256")).strip():
                    self.blocker_shas.add(ev_sha)
                items = _build_fact_check_items(details)
                self._emit(
                    "fc-warn",
                    "fact_check_issues",
                    "fact_check",
                    "writer",
                    "Fact Check found issues to fix",
                    summary=f"{len(items)} area{'s' if len(items) != 1 else ''} flagged before Independent Review.",
                    timestamp=ts,
                    status_label="Fixes needed",
                    tone="warn",
                    fact_check_items=items,
                )
            elif ev_type == "review_verdict_saved":
                if (
                    vm := self._consume_verdict(_str(details.get("ir_sha256")).strip())
                ) is not None:
                    self.append_verdict(vm, fallback_ts=ts)
            elif ev_type == "draft_approved_for_compile":
                self.saw_draft_approved = True
                self._emit(
                    "approve",
                    "draft_approved",
                    "you",
                    "writer",
                    "You approved the final draft",
                    summary="You confirmed this draft is ready to export to Word.",
                    timestamp=ts,
                    status_label="Draft approved",
                    tone="ok",
                )
            elif ev_type == "compiled":
                delivs = self.deliverables
                if not delivs and (fname := _sanitize_filename(details.get("docx_file"))):
                    delivs = (
                        ActivityDeliverable(
                            "docx_path", _DELIVERABLE_LABELS["docx_path"], fname, None
                        ),
                    )
                self._emit_final_ready(delivs, ts)

    def synthesize_missing(
        self, *, phase: str, plan_approved: bool, draft_approved: bool, is_compiled: bool
    ) -> None:
        # Fill in any revision present in the DB that lacked a matching manuscript_saved event.
        for rev, _sha, ts in self.rev_index.meta:
            if rev not in self.seen_draft_revs:
                self._append_draft_event(rev, ts)
        for idx, vm in enumerate(self.verdict_maps):
            if idx not in self.used_verdicts:
                self.used_verdicts.add(idx)
                self.append_verdict(vm)
        if (
            phase.strip().upper() in ("VERIFY_AND_REVISE", "COMPILE", "COMPLETE")
            and self.latest_draft_number is not None
            and self.latest_draft_number not in self.blocker_revs
            and (not self.latest_sha or self.latest_sha not in self.blocker_shas)
            and self.latest_draft_number not in self.passed_fc_revs
            and self.review_round_count == 0
        ):
            self.append_fact_check_passed(self.latest_draft_number, "")
        if plan_approved and not self.saw_plan_approved:
            self._emit(
                "plan",
                "plan_approved",
                "you",
                "writer",
                "You approved the essay plan",
                prepend=True,
                summary="You gave the go-ahead for the Writer to start drafting.",
                status_label="Plan approved",
                tone="ok",
            )
        if draft_approved and not self.saw_draft_approved:
            self._emit(
                "approve",
                "draft_approved",
                "you",
                "writer",
                "You approved the final draft",
                summary="You confirmed this draft is ready to export to Word.",
                status_label="Draft approved",
                tone="ok",
            )
        if is_compiled and not self.saw_final_ready:
            self._emit_final_ready(self.deliverables)


def _compute_readiness(
    *,
    is_compiled: bool,
    draft_approved: bool,
    deliverables: tuple[ActivityDeliverable, ...],
    latest_draft_number: int | None,
    review_round_count: int,
    last_verdict_passed: bool | None,
    last_verdict_is_current: bool,
) -> FinalWordReadiness:
    if is_compiled:
        primary = deliverables[0].filename if deliverables else ""
        detail = (
            f"{primary} is ready to open from your essay folder."
            if primary
            else "Your finished Word document has been saved in your essay folder."
        )
        return FinalWordReadiness(
            True, "Your final Word file is ready", detail, "Ready ✓", "ok", deliverables
        )
    if draft_approved:
        return FinalWordReadiness(
            False,
            "Ready to build your final Word file",
            "You approved the final draft. Export it to Word whenever you are ready.",
            "Ready to export",
            "info",
            deliverables,
        )
    if last_verdict_passed is True and last_verdict_is_current:
        return FinalWordReadiness(
            False,
            "Waiting for your final approval",
            "The Independent Reviewer approved your latest draft. Look it over and approve when ready.",
            "Needs approval",
            "info",
            (),
        )
    if last_verdict_passed is False and last_verdict_is_current:
        return FinalWordReadiness(
            False,
            "Revisions in progress",
            "The Independent Reviewer asked for changes before building the final Word file.",
            "In review",
            "warn",
            (),
        )
    if review_round_count > 0:
        return FinalWordReadiness(
            False,
            "Earlier review recorded",
            "A review round is saved; finish checking your latest draft before exporting.",
            "In review",
            "warn",
            (),
        )
    if latest_draft_number is not None:
        return FinalWordReadiness(
            False,
            "Draft in progress",
            "Finish automatic checks and independent review before your Word file is ready.",
            "Drafting",
            "neutral",
            (),
        )
    return FinalWordReadiness(
        False,
        "Not ready yet",
        "Your final Word file will appear here once your plan is approved, drafted, reviewed, and exported.",
        "Not started",
        "neutral",
        (),
    )


def _build_edges_and_roles(
    events: list[ActivityTimelineEvent],
    *,
    plan_approved: bool,
    draft_approved: bool,
    is_compiled: bool,
    latest_draft_number: int | None,
    review_round_count: int,
    last_verdict_passed: bool | None,
    last_verdict_is_current: bool,
) -> tuple[tuple[ActivityFlowEdge, ...], tuple[ActivityRoleSummary, ...]]:
    you_ids = tuple(
        e.event_id for e in events if e.sender_role == "you" and e.recipient_role == "writer"
    )
    draft_ids = tuple(e.event_id for e in events if e.kind == "draft_saved")
    fc_events = [e for e in events if e.kind in ("fact_check_passed", "fact_check_issues")]
    fc_ids = tuple(e.event_id for e in fc_events)
    latest_fc = fc_events[-1] if fc_events else None
    rw_events = [e for e in events if e.kind == "review_round" and e.recipient_role == "writer"]
    rw_ids = tuple(e.event_id for e in rw_events)
    rf_ids = tuple(
        e.event_id
        for e in events
        if (e.kind == "review_round" and e.recipient_role == "final") or e.kind == "final_ready"
    )

    yw: tuple[str, Tone] = (
        ("Plan approved", "ok")
        if plan_approved
        else (("Notes shared", "info") if you_ids else ("Waiting for plan", "neutral"))
    )
    wf: tuple[str, Tone] = (
        (f"Draft {latest_draft_number}", "info")
        if latest_draft_number is not None
        else ("Not drafted yet", "neutral")
    )
    fr: tuple[str, Tone] = (
        ("Fixes needed", "warn")
        if latest_fc is not None and latest_fc.kind == "fact_check_issues"
        else (("Facts checked ✓", "ok") if latest_fc is not None else ("Pending", "neutral"))
    )
    if rw_events:
        rw_n = len(rw_events[-1].requested_changes)
        rw: tuple[str, Tone] = (_plural_changes(rw_n) if rw_n > 0 else "Changes needed", "warn")
    else:
        rw = ("No revisions yet", "neutral")
    if is_compiled:
        rf: tuple[str, Tone] = ("Final Word ready ✓", "ok")
    elif last_verdict_passed is True and last_verdict_is_current:
        rf = ("Approved ✓", "ok")
    elif last_verdict_passed is False and last_verdict_is_current:
        rf = ("Needs changes", "warn")
    else:
        rf = (
            ("Review outdated", "warn")
            if review_round_count > 0
            else ("Waiting for review", "neutral")
        )

    edges = (
        ActivityFlowEdge(
            "you_to_writer", "you", "writer", yw[0], yw[1], bool(you_ids or plan_approved), you_ids
        ),
        ActivityFlowEdge(
            "writer_to_fact_check",
            "writer",
            "fact_check",
            wf[0],
            wf[1],
            bool(draft_ids or latest_draft_number is not None),
            draft_ids,
        ),
        ActivityFlowEdge(
            "fact_check_to_reviewer", "fact_check", "reviewer", fr[0], fr[1], bool(fc_ids), fc_ids
        ),
        ActivityFlowEdge(
            "reviewer_to_writer", "reviewer", "writer", rw[0], rw[1], bool(rw_ids), rw_ids
        ),
        ActivityFlowEdge(
            "reviewer_to_final",
            "reviewer",
            "final",
            rf[0],
            rf[1],
            bool(rf_ids or is_compiled),
            rf_ids,
        ),
    )

    counts: dict[RoleId, int] = {r: 0 for r in _ROLE_ORDER}
    for ev in events:
        counts[ev.sender_role] += 1

    # Reflect current approvals only so invalidated historical events never look active.
    role_status: dict[RoleId, tuple[str, Tone]] = {
        "you": ("Draft approved", "ok")
        if draft_approved
        else (
            ("Plan approved", "ok")
            if plan_approved
            else (("Notes added", "info") if counts["you"] > 0 else ("Ready to approve", "neutral"))
        ),
        "writer": (f"Draft {latest_draft_number} saved", "info")
        if latest_draft_number is not None
        else ("Waiting for plan", "neutral"),
        "fact_check": ("Issues found", "warn")
        if latest_fc is not None and latest_fc.kind == "fact_check_issues"
        else (
            ("Facts checked ✓", "ok") if latest_fc is not None else ("Waiting for draft", "neutral")
        ),
        "reviewer": ("Approved ✓", "ok")
        if last_verdict_passed is True and last_verdict_is_current
        else (
            ("Sent feedback", "warn")
            if last_verdict_passed is False and last_verdict_is_current
            else (
                ("Earlier review", "warn")
                if review_round_count > 0
                else ("Waiting for checks", "neutral")
            )
        ),
    }
    roles = tuple(
        ActivityRoleSummary(r, *_ROLE_META[r], *role_status[r], counts[r]) for r in _ROLE_ORDER
    )
    return edges, roles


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
    decision_checks: DecisionChecksSummary | Mapping[str, Any] | None = None,
) -> ActivityViewPayload:
    """Build a plain-English, float-free Progress & Review view payload."""
    lang_map = {
        "en": "en",
        "zh-hk": "zh-HK",
        "yue": "zh-HK",
        "zh-cn": "zh-CN",
    }
    lang = "en"
    if isinstance(ui_language, str) and len(ui_language) <= 256:
        cleaned = _strip_control_and_bidi(ui_language).strip().lower()
        lang = lang_map.get(cleaned, "en")

    rev_index = _index_revisions(revisions)
    resolved_latest_sha = _str(latest_ir_sha256).strip() or rev_index.latest_sha
    verified_deliverables = _coerce_deliverables(deliverables)
    verdict_maps = [m for raw in review_verdicts if (m := _as_mapping(raw)) is not None]

    assembler = _TimelineAssembler(
        rev_index, resolved_latest_sha, verdict_maps, verified_deliverables
    )
    assembler.process_provenance(provenance_events)
    assembler.synthesize_missing(
        phase=phase,
        plan_approved=plan_approved,
        draft_approved=draft_approved,
        is_compiled=is_compiled,
    )

    readiness = _compute_readiness(
        is_compiled=is_compiled,
        draft_approved=draft_approved,
        deliverables=verified_deliverables,
        latest_draft_number=assembler.latest_draft_number,
        review_round_count=assembler.review_round_count,
        last_verdict_passed=assembler.last_verdict_passed,
        last_verdict_is_current=assembler.last_verdict_is_current,
    )
    flow_edges, roles = _build_edges_and_roles(
        assembler.events,
        plan_approved=plan_approved,
        draft_approved=draft_approved,
        is_compiled=is_compiled,
        latest_draft_number=assembler.latest_draft_number,
        review_round_count=assembler.review_round_count,
        last_verdict_passed=assembler.last_verdict_passed,
        last_verdict_is_current=assembler.last_verdict_is_current,
    )
    empty_reason = (
        None
        if assembler.events
        else "No activity saved yet. Approve your essay plan to see drafting, automatic checks, and independent review appear here."
    )
    return ActivityViewPayload(
        ACTIVITY_VIEW_SCHEMA_VERSION,
        lang,
        roles,
        flow_edges,
        tuple(assembler.events),
        readiness,
        assembler.latest_draft_number,
        assembler.review_round_count,
        empty_reason,
        decision_checks=_coerce_decision_checks(decision_checks),
    )
