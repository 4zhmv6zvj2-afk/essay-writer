"""Pure non-sqlite3 schema DDL, meta keys, errors, and codec helpers for ``sequence.db``."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Literal

from essay_writer.domain.ir import AssignmentContract, ClaimGraph, content_sha256
from essay_writer.domain.manual_citation_codec import (
    DRAFT_APPROVED_MANUAL_DIGEST_KEY as DRAFT_APPROVED_MANUAL_DIGEST_KEY,
)
from essay_writer.domain.manual_citation_codec import (
    MANUAL_CITATIONS_META_KEY as MANUAL_CITATIONS_META_KEY,
)
from essay_writer.domain.manual_citation_codec import (
    REVIEW_MANUAL_CITATIONS_DIGEST_KEY as REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
)
from essay_writer.domain.text_norm import BIDI_AND_CONTROL_TRANS
from essay_writer.store.sequence_db_recovery import SEQUENCE_DB_NAME
from essay_writer.workspace.paths import work_dir

PLAN_APPROVED_META_KEY: Final[str] = "plan_approved_sha256"
PRE_DRAFT_AUTOSAVE_SHA_KEY: Final[str] = "pre_draft_autosave_ir_sha256"
DRAFT_APPROVED_META_KEY: Final[str] = "draft_approved_ir_sha256"
COMPILED_IR_META_KEY: Final[str] = "compiled_ir_sha256"
COMPILED_DELIVERABLES_META_KEY: Final[str] = "compiled_deliverables_json"
WORD_COUNT_ACK_META_KEY: Final[str] = "word_count_acknowledged_ir_sha256"
WRITING_SHEET_STATUS_META_KEY: Final[str] = "writing_sheet_status"
WRITING_SHEET_GUIDES_META_KEY: Final[str] = "writing_sheet_guides"
VERSION_ARCHIVED_META_KEY: Final[str] = "version_archived"
VERSION_ARCHIVED_AT_META_KEY: Final[str] = "version_archived_at"
VERSION_ARCHIVED_IR_META_KEY: Final[str] = "version_archived_ir_sha256"
VERSION_ARCHIVED_REASON_META_KEY: Final[str] = "version_archived_reason"
CONTRACT_REOPEN_REQUIRED_META_KEY: Final[str] = "contract_reopen_required"
DRAFTING_REOPEN_REQUIRED_META_KEY: Final[str] = "drafting_reopen_required"
TUTOR_COMMENTS_META_KEY: Final[str] = "tutor_comments"
WritingSheetStatus = Literal["pending", "imported", "skipped"]
VALID_WRITING_SHEET_STATUSES: Final[frozenset[str]] = frozenset({"pending", "imported", "skipped"})
VersionArchiveReason = Literal["compiled", "superseded"]
VALID_VERSION_ARCHIVE_REASONS: Final[frozenset[str]] = frozenset({"compiled", "superseded"})
MAX_TUTOR_COMMENTS: Final[int] = 200
MAX_TUTOR_COMMENT_CHARS: Final[int] = 2_000
MAX_TUTOR_EXCERPT_CHARS: Final[int] = 400
MAX_TUTOR_AUTHOR_CHARS: Final[int] = 120
MAX_TUTOR_DATE_CHARS: Final[int] = 64
MAX_TUTOR_HEADING_CHARS: Final[int] = 200

FORGED_IMPORT_META_KEYS: Final[tuple[str, ...]] = (
    DRAFT_APPROVED_META_KEY,
    DRAFT_APPROVED_MANUAL_DIGEST_KEY,
    REVIEW_MANUAL_CITATIONS_DIGEST_KEY,
    PLAN_APPROVED_META_KEY,
    WORD_COUNT_ACK_META_KEY,
    "word_count_acknowledged",
    COMPILED_IR_META_KEY,
    COMPILED_DELIVERABLES_META_KEY,
    VERSION_ARCHIVED_META_KEY,
    VERSION_ARCHIVED_AT_META_KEY,
    VERSION_ARCHIVED_IR_META_KEY,
    VERSION_ARCHIVED_REASON_META_KEY,
    PRE_DRAFT_AUTOSAVE_SHA_KEY,
    WRITING_SHEET_STATUS_META_KEY,
)

IR_BOUND_PENDING_ACTIONS: Final[tuple[str, ...]] = (
    "commit_section",
    "writing_sheet_import",
    "writing_sheet_skip",
    "approve_plan",
    "approve_draft",
    "delete_project",
    "restore_backup",
)


class ManuscriptHashMismatchError(ValueError):
    """Raised when a conditional manuscript write observes a stale revision hash."""


class ArchivedSequenceError(ValueError):
    """Raised when a write targets an archived, read-only essay version or module."""

    def __init__(self, message: str, *, code: str = "version-archived-readonly") -> None:
        super().__init__(message)
        self.code = code


SCHEMA_SQL: Final[tuple[str, ...]] = (
    "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS contracts (id INTEGER PRIMARY KEY CHECK (id = 1), "
    "contract_sha256 TEXT NOT NULL, payload_json TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS stylometric_profiles (id INTEGER PRIMARY KEY CHECK (id = 1), "
    "payload_json TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS evidence_catalogs (id INTEGER PRIMARY KEY CHECK (id = 1), "
    "catalog_sha256 TEXT NOT NULL, payload_json TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS claim_graphs (id INTEGER PRIMARY KEY CHECK (id = 1), "
    "payload_json TEXT NOT NULL, updated_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS manuscript_revisions (revision INTEGER PRIMARY KEY, "
    "ir_sha256 TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS review_verdicts (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "ir_sha256 TEXT NOT NULL, passed INTEGER NOT NULL, payload_json TEXT NOT NULL, "
    "created_at TEXT NOT NULL)",
    "CREATE INDEX IF NOT EXISTS idx_review_verdicts_ir_passed "
    "ON review_verdicts (ir_sha256, passed, id)",
    "CREATE TABLE IF NOT EXISTS pending_tx (tx_id TEXT PRIMARY KEY, action TEXT NOT NULL, "
    "base_ir_sha256 TEXT NOT NULL, payload_json TEXT NOT NULL, created_at TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS provenance_events (id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "event_type TEXT NOT NULL, actor TEXT NOT NULL, summary TEXT NOT NULL, "
    "details_json TEXT NOT NULL, created_at TEXT NOT NULL)",
)


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


def empty_gate_blocker_summary() -> dict[str, Any]:
    """Return a fresh zeroed code-only gate blocker summary."""
    return {
        "blocked_commits": 0,
        "total_blockers": 0,
        "by_code": {},
        "latest_revision_codes": [],
    }


def safe_json_loads(raw: Any) -> Any:
    """Parse JSON text safely, returning ``{}`` if malformed or non-string."""
    if not isinstance(raw, str):
        return {}
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return {}


def summarize_gate_blocker_rows(
    raw_details_rows: Sequence[Any],
    *,
    latest_revision: int | None,
) -> dict[str, Any]:
    """Aggregate code-only counts from ``gate_blockers`` provenance ``details_json`` rows.

    ``by_code`` keys are sorted alphabetically for deterministic output across
    direct calls, health reports, and ``sort_keys=True`` support bundles.
    """
    blocked_commits = 0
    total_blockers = 0
    by_code: dict[str, int] = {}
    latest_revision_codes: list[str] = []

    for raw_details in raw_details_rows:
        blocked_commits += 1
        details: Any
        if isinstance(raw_details, Mapping):
            details = raw_details
        elif isinstance(raw_details, str):
            try:
                details = json.loads(raw_details)
            except (json.JSONDecodeError, ValueError):
                continue
        else:
            continue
        if not isinstance(details, Mapping):
            continue

        valid_counts: dict[str, int] = {}
        raw_code_counts = details.get("blocker_code_counts")
        if isinstance(raw_code_counts, Mapping):
            for raw_code, raw_cnt in raw_code_counts.items():
                if (
                    isinstance(raw_code, str)
                    and raw_code.strip()
                    and isinstance(raw_cnt, int)
                    and not isinstance(raw_cnt, bool)
                    and raw_cnt > 0
                ):
                    code = raw_code.strip()
                    valid_counts[code] = valid_counts.get(code, 0) + raw_cnt

        if valid_counts:
            for code, cnt in valid_counts.items():
                by_code[code] = by_code.get(code, 0) + cnt
            total_blockers += sum(valid_counts.values())
        else:
            raw_count = details.get("blocker_count")
            if isinstance(raw_count, int) and not isinstance(raw_count, bool) and raw_count > 0:
                total_blockers += raw_count

        row_rev = details.get("revision")
        if (
            latest_revision is not None
            and isinstance(row_rev, int)
            and not isinstance(row_rev, bool)
            and row_rev == latest_revision
        ):
            codes: list[str] = []
            raw_codes = details.get("blocker_codes")
            if isinstance(raw_codes, list):
                codes = list(
                    dict.fromkeys(
                        item.strip() for item in raw_codes if isinstance(item, str) and item.strip()
                    )
                )
            if not codes and valid_counts:
                codes = list(valid_counts.keys())
            latest_revision_codes = codes

    return {
        "blocked_commits": blocked_commits,
        "total_blockers": total_blockers,
        "by_code": dict(sorted(by_code.items())),
        "latest_revision_codes": latest_revision_codes,
    }


def _clean_tutor_text(value: object, max_chars: int, *, multiline: bool = False) -> str:
    cleaned = str(value or "").translate(BIDI_AND_CONTROL_TRANS)
    if multiline:
        cleaned = cleaned.replace("\r\n", "\n").replace("\r", "\n")
        cleaned = "\n".join(line for raw in cleaned.split("\n") if (line := " ".join(raw.split())))
    else:
        cleaned = " ".join(cleaned.split())
    return cleaned[:max_chars].rstrip()


def normalize_tutor_comments(
    comments: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Validate, cap, and normalize tutor comment checklist entries for ``meta`` storage."""
    raw_comments: object = comments
    if isinstance(raw_comments, (str, bytes)) or not isinstance(raw_comments, Sequence):
        raise TypeError("comments must be a sequence of mappings")
    normalized: list[dict[str, Any]] = []
    for raw in comments:
        if len(normalized) >= MAX_TUTOR_COMMENTS:
            break
        if not isinstance(raw, Mapping):
            raise TypeError(f"Each tutor comment must be a mapping, got {type(raw).__name__}")
        comment_text = _clean_tutor_text(
            raw.get("comment_text"), MAX_TUTOR_COMMENT_CHARS, multiline=True
        )
        if not comment_text:
            continue
        idx = len(normalized) + 1
        comment_id = _clean_tutor_text(raw.get("comment_id"), 64) or f"tutor-comment-{idx}"
        author = _clean_tutor_text(raw.get("author"), MAX_TUTOR_AUTHOR_CHARS) or "Tutor"
        raw_date = raw.get("date")
        date_val = (
            _clean_tutor_text(raw_date, MAX_TUTOR_DATE_CHARS) or None
            if isinstance(raw_date, str)
            else None
        )
        quoted_excerpt = _clean_tutor_text(raw.get("quoted_excerpt"), MAX_TUTOR_EXCERPT_CHARS)
        section_heading = _clean_tutor_text(raw.get("section_heading"), MAX_TUTOR_HEADING_CHARS)
        resolved = bool(raw.get("resolved", False))
        is_reply = bool(raw.get("is_reply", False))
        entry: dict[str, Any] = {
            "comment_id": comment_id,
            "author": author,
            "date": date_val,
            "comment_text": comment_text,
            "quoted_excerpt": quoted_excerpt,
            "section_heading": section_heading,
            "resolved": resolved,
        }
        if is_reply:
            entry["is_reply"] = True
        normalized.append(entry)
    return normalized


def filter_displayable_tutor_comments(
    comments: Sequence[Any],
) -> list[dict[str, Any]]:
    """Return only unresolved top-level tutor comments (dropping Word replies and resolved items)."""
    out: list[dict[str, Any]] = []
    for raw in comments:
        if not isinstance(raw, Mapping):
            continue
        if bool(raw.get("resolved", False)) or bool(raw.get("is_reply", False)):
            continue
        out.append(dict(raw))
    return out


def compute_plan_sha256(contract: AssignmentContract, claim_graph: ClaimGraph) -> str:
    return content_sha256(
        {
            "contract_sha256": contract.content_sha256(),
            "claim_graph_sha256": claim_graph.content_sha256(),
        }
    )


def format_version_archived_brief(seq_id: str, reason: str | None) -> str:
    """Return a concise read-only status sentence for compiled vs superseded versions."""
    if reason == "superseded":
        return f"Version {seq_id} is a read-only saved version."
    return f"Version {seq_id} is finished and archived."


def version_archived_status_label(
    *,
    version_archived: bool,
    version_archived_reason: str | None,
    module_archived: bool = False,
) -> str:
    """Return the canonical status label for an essay version or archived module."""
    if module_archived:
        return "Completed (archived)"
    if version_archived:
        return (
            "Saved version" if version_archived_reason == "superseded" else "Completed (archived)"
        )
    return "Current"


def version_archived_readonly_message(
    essay_id: str | None,
    version_archived_reason: str | None,
) -> str:
    """Return an honest plain-English read-only message for compiled vs superseded versions."""
    if version_archived_reason == "superseded":
        if essay_id:
            return (
                f"Version {essay_id} is a read-only saved version because a newer version was "
                "started. Switch to the current version or start a new version to make changes."
            )
        return "This saved essay version is read-only because a newer version was started."
    if essay_id:
        return (
            f"Version {essay_id} is finished and archived so your approved Word file stays "
            "protected. Start a new version to make changes."
        )
    return "This completed essay version is archived and read-only."


def sequence_db_path(essay_id: str) -> Path:
    """Return ``work_dir(essay_id) / 'sequence.db'``."""
    return work_dir(essay_id) / SEQUENCE_DB_NAME
