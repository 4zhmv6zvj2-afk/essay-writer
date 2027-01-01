"""Pure, stdlib-only item models and tutor-comment coercion for ``ActivityViewPayload``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal

from essay_ui._model_helpers import (
    as_mapping,
    as_seq,
    clean_opt_str,
    clean_str,
    dataclass_to_dict,
)
from essay_ui.activity_text import Tone, strip_control_and_bidi

MAX_ACTIVITY_TUTOR_COMMENTS: Final[int] = 200
_MAX_COMMENT_ID_CHARS: Final[int] = 64
_MAX_AUTHOR_CHARS: Final[int] = 120
_MAX_DATE_CHARS: Final[int] = 64
_MAX_COMMENT_TEXT_CHARS: Final[int] = 2_000
_MAX_EXCERPT_CHARS: Final[int] = 400
_MAX_HEADING_CHARS: Final[int] = 200

ChangeSeverity = Literal["blocker", "advisory"]
ClaimCheckStatus = Literal["Supported", "Advisory", "Needs revision"]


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
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class ActivityRequestedChange:
    section_label: str
    reason: str
    excerpt: str
    suggested_action: str
    severity: ChangeSeverity = "blocker"

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class ActivityDeliverable:
    key: str
    label: str
    filename: str
    file_uri: str | None

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


@dataclass(frozen=True)
class ActivityTutorComment:
    """One displayable, scrubbed supervisor comment attached to the active essay version."""

    comment_id: str
    author: str
    date: str | None
    comment_text: str
    quoted_excerpt: str
    section_heading: str
    resolved: bool = False

    def to_dict(self) -> dict[str, Any]:
        return dataclass_to_dict(self)


def _clean_single(raw: object, max_chars: int) -> str:
    cleaned = " ".join(strip_control_and_bidi(clean_str(raw)).split())
    return cleaned[:max_chars].rstrip()


def _clean_multiline(raw: object, max_chars: int) -> str:
    cleaned = strip_control_and_bidi(clean_str(raw)).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in cleaned.split("\n")]
    joined = "\n".join(line for line in lines if line).strip()
    return joined[:max_chars].rstrip()


def coerce_activity_tutor_comments(
    raw: Sequence[Mapping[str, Any] | object] | None,
) -> tuple[ActivityTutorComment, ...]:
    """Coerce, filter (dropping resolved and replies), and bound persisted tutor comments."""
    out: list[ActivityTutorComment] = []
    for item in as_seq(raw):
        if len(out) >= MAX_ACTIVITY_TUTOR_COMMENTS:
            break
        m = as_mapping(item)
        if m is None:
            continue
        if bool(m.get("resolved", False)) or bool(m.get("is_reply", False)):
            continue
        comment_text = _clean_multiline(m.get("comment_text"), _MAX_COMMENT_TEXT_CHARS)
        if not comment_text:
            continue
        idx = len(out) + 1
        comment_id = _clean_single(m.get("comment_id"), _MAX_COMMENT_ID_CHARS) or (
            f"tutor-comment-{idx}"
        )
        author = _clean_single(m.get("author"), _MAX_AUTHOR_CHARS) or "Tutor"
        raw_date = clean_opt_str(m.get("date"))
        date_val = _clean_single(raw_date, _MAX_DATE_CHARS) or None if raw_date else None
        quoted_excerpt = _clean_single(m.get("quoted_excerpt"), _MAX_EXCERPT_CHARS)
        section_heading = _clean_single(m.get("section_heading"), _MAX_HEADING_CHARS)
        out.append(
            ActivityTutorComment(
                comment_id=comment_id,
                author=author,
                date=date_val,
                comment_text=comment_text,
                quoted_excerpt=quoted_excerpt,
                section_heading=section_heading,
                resolved=False,
            )
        )
    return tuple(out)


def resolve_fact_check_status(
    latest_fc_kind: str | None,
    *,
    issues_label: str,
    empty_label: str,
) -> tuple[str, Tone]:
    """Return status label and tone for the latest fact-check event."""
    if latest_fc_kind is None:
        return (empty_label, "neutral")
    if latest_fc_kind == "fact_check_issues":
        return (issues_label, "warn")
    return ("Facts checked ✓", "ok")


def resolve_reviewer_role_status(
    *,
    last_verdict_passed: bool | None,
    last_verdict_is_current: bool,
    review_round_count: int,
) -> tuple[str, Tone]:
    """Return status label and tone for the independent reviewer role card."""
    if last_verdict_is_current and last_verdict_passed is True:
        return ("Approved ✓", "ok")
    if last_verdict_is_current and last_verdict_passed is False:
        return ("Sent feedback", "warn")
    if review_round_count > 0:
        return ("Earlier review", "warn")
    return ("Waiting for checks", "neutral")
