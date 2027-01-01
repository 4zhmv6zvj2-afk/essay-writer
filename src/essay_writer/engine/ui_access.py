"""Shared Companion UI sequence discovery, read-only snapshot access, write validation, and Unicode hygiene.

Strictly free of MCP, server, and ``sqlite3`` imports: every database read goes
through ``SequenceStore.open_readonly`` inside ``SequenceStore.readonly_snapshot()``
wrapped in ``store.sequence_db.run_readonly_safe``, and every path boundary checks
both symlinks and Windows NTFS junctions via ``workspace.paths.is_link`` and
``refuse_absolute_symlink_chain``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from essay_ui import EssayProjectOption
from essay_writer.domain.ir import AssignmentContract, ManuscriptIR
from essay_writer.domain.text_norm import BIDI_CONTROL_CHARS as BIDI_CONTROL_CHARS
from essay_writer.domain.text_norm import (
    strip_invisible_format_chars as strip_invisible_format_chars,
)
from essay_writer.engine.sequence_eval import (
    SequenceSnapshot,
    derive_phase,
    derive_phase_from_flags,
    load_sequence_snapshot,
)
from essay_writer.store.sequence_codecs import (
    version_archived_readonly_message,
    version_archived_status_label,
)
from essay_writer.store.sequence_db import (
    SEQUENCE_DB_NAME,
    SequenceStore,
    run_readonly_safe,
)
from essay_writer.workspace.paths import (
    ESSAY_ID,
    SEQUENCE_ID,
    SETUP_DIRNAME,
    is_archived,
    is_link,
    refuse_absolute_symlink_chain,
    work_dir,
    workspace_root,
)

MAX_UI_PROJECTS: Final[int] = 100
SHA256_HEX_RE: Final[re.Pattern[str]] = re.compile(r"\A[0-9a-fA-F]{64}\Z")

INVISIBLE_FORMAT_AND_SEP_CHARS: Final[frozenset[str]] = (
    frozenset("\u00ad\u180e\u200b\u200c\u200d\u2060\ufeff\u2028\u2029") | BIDI_CONTROL_CHARS
)


class UiActionError(Exception):
    """Typed plain-language refusal raised by companion UI engine actions."""

    def __init__(
        self,
        code: str,
        message: str,
        next_step: str = "",
        *,
        essay_id: str | None = None,
        phase: str | None = None,
        data: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.next_step = next_step
        self.essay_id = essay_id
        self.phase = phase
        self.data: dict[str, Any] | None = dict(data) if data is not None else None


@dataclass(frozen=True)
class DiscoveredProject:
    """Read-only Companion UI project entry discovered under the workspace."""

    option: EssayProjectOption
    is_current: bool
    is_effectively_archived: bool
    mtime_ns: int
    db_file: Path


@dataclass(frozen=True)
class WritableEssay:
    """Validated writable essay handle paired with its pre-write snapshot and phase."""

    essay_id: str
    db_file: Path
    store: SequenceStore
    snapshot: SequenceSnapshot
    phase: str


@dataclass(frozen=True)
class _CandidateEntry:
    seq_id: str
    module: str
    mod_archived: bool
    is_current: bool
    mtime_ns: int
    db_file: Path


def is_forbidden_unicode_char(ch: str, *, allow_multiline_ws: bool = False) -> bool:
    """Return True if ``ch`` is C0/C1 control, Unicode ``Cf``, bidi, or invisible separator."""
    if allow_multiline_ws and ch in ("\n", "\r", "\t"):
        return False
    code = ord(ch)
    return (
        code <= 0x1F
        or code == 0x7F
        or (0x80 <= code <= 0x9F)
        or ch in INVISIBLE_FORMAT_AND_SEP_CHARS
        or unicodedata.category(ch) == "Cf"
    )


def has_forbidden_single_line_chars(text: str) -> bool:
    """Return True when ``text`` contains any C0/C1, ``Cf``, bidi, or invisible separator."""
    return any(is_forbidden_unicode_char(ch, allow_multiline_ws=False) for ch in text)


def has_forbidden_multiline_chars(text: str) -> bool:
    """Return True when ``text`` contains forbidden characters other than ``\\n``, ``\\r``, ``\\t``."""
    return any(is_forbidden_unicode_char(ch, allow_multiline_ws=True) for ch in text)


def strip_forbidden_unicode_chars(text: str, *, allow_multiline_ws: bool = False) -> str:
    """Strip C0/C1 controls, Unicode ``Cf``, bidi, and invisible separators."""
    if not text:
        return ""
    space_chars = (
        ("\u2028", "\u2029") if allow_multiline_ws else ("\t", "\n", "\r", "\u2028", "\u2029")
    )
    return "".join(
        " " if ch in space_chars else ch
        for ch in text
        if ch in space_chars
        or not is_forbidden_unicode_char(ch, allow_multiline_ws=allow_multiline_ws)
    )


def parse_sha256(raw: object) -> str | None:
    """Return a lowercase 64-character hex SHA-256 string, or ``None`` if invalid."""
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    return cleaned.lower() if SHA256_HEX_RE.fullmatch(cleaned) is not None else None


def parse_version_dirname(name: str) -> int | None:
    if not name or not name.isascii() or not name.isdigit() or name.startswith("0"):
        return None
    num = int(name)
    return num if num >= 1 else None


def validate_explicit_essay_id(raw: str) -> str:
    """Validate an explicit module or sequence ID for read-only Companion UI queries."""
    if (
        not isinstance(raw, str)
        or has_forbidden_single_line_chars(raw)
        or any(ch in raw for ch in ("/", "\\"))
    ):
        raise ValueError("Use a valid essay ID such as URB7010-1.")
    cleaned = raw.strip()
    if (
        not cleaned
        or ".." in cleaned
        or not (SEQUENCE_ID.fullmatch(cleaned) or ESSAY_ID.fullmatch(cleaned))
    ):
        raise ValueError("Use a valid essay ID such as URB7010-1.")
    return cleaned


def project_title(manuscript: ManuscriptIR | None, contract: AssignmentContract | None) -> str:
    """Return the preferred plain-text title for a discovered essay sequence."""
    if manuscript is not None and manuscript.title.strip():
        return manuscript.title.strip()
    if contract is not None and contract.question.strip():
        return contract.question.strip()
    return ""


def read_readonly_sequence[T](
    seq_id: str,
    db_file: Path,
    reader: Callable[[SequenceStore], T],
) -> T:
    """Open ``db_file`` read-only inside one verified snapshot after link/junction checks."""
    if is_link(db_file):
        raise OSError("sequence.db cannot be a symlink or junction.")
    refuse_absolute_symlink_chain(db_file)
    ro_store = SequenceStore.open_readonly(seq_id, db_path=db_file)

    def _run() -> T:
        with ro_store.readonly_snapshot():
            return reader(ro_store)

    return run_readonly_safe(_run)


def _project_sort_bucket(is_current: bool, is_archived: bool) -> int:
    if not is_current:
        return 2
    return 1 if is_archived else 0


def discover_projects_readonly() -> list[DiscoveredProject]:
    """Discover up to ``MAX_UI_PROJECTS`` readable vNext ``sequence.db`` essays without writes."""
    essay_root = workspace_root() / SETUP_DIRNAME
    try:
        refuse_absolute_symlink_chain(essay_root)
    except OSError:
        return []
    if is_link(essay_root) or not essay_root.is_dir():
        return []

    candidates: list[_CandidateEntry] = []
    seen_ids: set[str] = set()
    seen_realpaths: set[Path] = set()

    try:
        mod_dirs = sorted(essay_root.iterdir(), key=lambda p: p.name)
    except OSError:
        return []

    for mod_dir in mod_dirs:
        if is_link(mod_dir) or not mod_dir.is_dir() or not ESSAY_ID.fullmatch(mod_dir.name):
            continue
        mod_archived = is_archived(mod_dir.name, folder=mod_dir)

        versions_dir = mod_dir / "versions"
        if versions_dir.is_dir() and not is_link(versions_dir):
            numbered: list[tuple[int, Path]] = []
            try:
                version_children = list(versions_dir.iterdir())
            except OSError:
                version_children = []
            for child in version_children:
                if is_link(child) or not child.is_dir():
                    continue
                ver_num = parse_version_dirname(child.name)
                if ver_num is None:
                    continue
                numbered.append((ver_num, child))
            numbered.sort(key=lambda item: (item[0], item[1].name))

            for ver_num, child in numbered:
                seq_id = f"{mod_dir.name}-{ver_num}"
                try:
                    resolved_child = child.resolve()
                except OSError:
                    continue
                if seq_id in seen_ids or resolved_child in seen_realpaths:
                    continue

                db_file = child / SEQUENCE_DB_NAME
                if db_file.is_file() and not is_link(db_file):
                    try:
                        refuse_absolute_symlink_chain(db_file)
                        mtime_ns = db_file.stat().st_mtime_ns
                    except OSError:
                        continue
                    candidates.append(
                        _CandidateEntry(
                            seq_id=seq_id,
                            module=mod_dir.name,
                            mod_archived=mod_archived,
                            is_current=True,
                            mtime_ns=mtime_ns,
                            db_file=db_file,
                        )
                    )
                    seen_ids.add(seq_id)
                    seen_realpaths.add(resolved_child)

    candidates.sort(
        key=lambda item: (
            _project_sort_bucket(item.is_current, item.mod_archived),
            -item.mtime_ns if item.is_current else 0,
            item.seq_id,
        )
    )

    found: list[DiscoveredProject] = []
    for cand in candidates:
        if len(found) >= MAX_UI_PROJECTS:
            break
        try:
            summary = read_readonly_sequence(
                cand.seq_id,
                cand.db_file,
                SequenceStore.load_project_option_summary,
            )
        except (OSError, ValueError):
            continue
        version_archived = summary.version_archived
        version_archived_reason = summary.version_archived_reason
        effectively_archived = bool(cand.mod_archived or version_archived)
        phase = derive_phase_from_flags(
            is_compiled_archived=summary.is_compiled_archived,
            has_contract=summary.has_contract,
            contract_reopen_required=summary.contract_reopen_required,
            has_evidence=summary.has_evidence,
            has_claim_graph=summary.has_claim_graph,
            plan_approved=summary.plan_approved,
            drafting_reopen_required=summary.drafting_reopen_required,
            has_manuscript=summary.has_manuscript,
            all_sections_drafted=summary.all_sections_drafted,
            review_passed=summary.review_passed,
            draft_approved_for_compile=summary.draft_approved_for_compile,
            compiled=summary.compiled,
        ).value
        option = EssayProjectOption(
            essay_id=cand.seq_id,
            module=cand.module,
            title=summary.title,
            phase=phase,
            version_archived=bool(version_archived),
            status_label=version_archived_status_label(
                version_archived=bool(version_archived),
                version_archived_reason=version_archived_reason,
                module_archived=cand.mod_archived,
            ),
            read_only=effectively_archived,
            version_archived_reason=version_archived_reason,
        )
        found.append(
            DiscoveredProject(
                option=option,
                is_current=True,
                is_effectively_archived=effectively_archived,
                mtime_ns=cand.mtime_ns,
                db_file=cand.db_file,
            )
        )

    found.sort(
        key=lambda item: (
            _project_sort_bucket(item.is_current, item.is_effectively_archived),
            -item.mtime_ns if item.is_current else 0,
            item.option.essay_id,
        )
    )
    return found


def pick_default_project(projects: list[DiscoveredProject]) -> DiscoveredProject | None:
    """Return the most recently updated non-archived project, falling back to archived."""
    candidates = [p for p in projects if p.is_current]
    if not candidates:
        return None
    candidates.sort(
        key=lambda item: (
            1 if item.is_effectively_archived else 0,
            -item.mtime_ns,
            item.option.essay_id,
        )
    )
    return candidates[0]


def select_project(
    essay_id: str | None,
) -> tuple[list[DiscoveredProject], DiscoveredProject | None, str | None]:
    """Discover projects and select the explicit or default entry plus any missing reason."""
    projects = discover_projects_readonly()
    if essay_id is not None:
        req_id = validate_explicit_essay_id(essay_id)
        selected = next((p for p in projects if p.option.essay_id == req_id), None)
        if selected is None:
            return projects, None, f"No readable essay project found for {req_id}."
        return projects, selected, None
    return projects, pick_default_project(projects), None


def resolve_draft_approved(ro_store: SequenceStore, snap: SequenceSnapshot) -> bool:
    """Return compile approval for archived snapshots or live cached approval otherwise."""
    if snap.version_archived and snap.manuscript is not None:
        return ro_store.is_draft_approved_for_compile(snap.manuscript.ir_sha256)
    return snap.draft_approved_for_compile


def validate_writable_essay(
    essay_id: object,
    *,
    error_cls: type[UiActionError] = UiActionError,
    version_archived_next_step: str = "Start a new version if you want to make changes.",
) -> WritableEssay:
    """Validate an essay ID, link/junction safety, archive state, and open a writable store."""
    if (
        not isinstance(essay_id, str)
        or has_forbidden_single_line_chars(essay_id)
        or any(ch in essay_id for ch in ("/", "\\"))
        or ".." in essay_id
    ):
        raise error_cls(
            "invalid-input",
            "Use a valid essay ID such as URB7010-1.",
            "Choose a valid essay project ID such as URB7010-1 and try again.",
        )
    cleaned = essay_id.strip()
    if not cleaned or not SEQUENCE_ID.fullmatch(cleaned):
        raise error_cls(
            "invalid-input",
            "Use a valid versioned essay ID such as URB7010-1.",
            "Choose a versioned essay project ID such as URB7010-1 and try again.",
        )

    seq_folder = work_dir(cleaned)
    try:
        refuse_absolute_symlink_chain(seq_folder)
    except OSError as exc:
        raise error_cls(
            "invalid-input",
            "This essay folder could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if is_link(seq_folder):
        raise error_cls(
            "invalid-input",
            "This essay folder cannot be a symlink or junction.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        )

    if not seq_folder.is_dir():
        raise error_cls(
            "not-found",
            f"Essay project {cleaned} was not found.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    db_file = seq_folder / SEQUENCE_DB_NAME
    try:
        refuse_absolute_symlink_chain(db_file)
    except OSError as exc:
        raise error_cls(
            "invalid-input",
            "This essay database path could not be verified safely.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        ) from exc

    if is_link(db_file):
        raise error_cls(
            "invalid-input",
            "This essay database path cannot be a symlink.",
            "Choose a valid essay project from the list and try again.",
            essay_id=cleaned,
        )

    if not db_file.is_file():
        raise error_cls(
            "not-found",
            f"No saved database was found for {cleaned}.",
            "Refresh the essay list and select an existing project.",
            essay_id=cleaned,
        )

    module_id = cleaned.rsplit("-", 1)[0]
    if is_archived(module_id):
        raise error_cls(
            "module-archived",
            "This module is archived and read-only.",
            "Unarchive the module or start a new essay project to make changes.",
            essay_id=cleaned,
        )

    try:
        snapshot = read_readonly_sequence(
            cleaned,
            db_file,
            lambda ro_store: load_sequence_snapshot(ro_store, include_profile=False),
        )
    except (OSError, ValueError) as exc:
        raise error_cls(
            "not-found",
            f"Could not read saved data for {cleaned}.",
            "Refresh the essay list and try again.",
            essay_id=cleaned,
        ) from exc

    phase = derive_phase(snapshot).value
    if snapshot.version_archived:
        raise error_cls(
            "version-archived-readonly",
            version_archived_readonly_message(None, snapshot.version_archived_reason),
            version_archived_next_step,
            essay_id=cleaned,
            phase=phase,
        )

    store = SequenceStore(cleaned, db_path=db_file)
    return WritableEssay(
        essay_id=cleaned,
        db_file=db_file,
        store=store,
        snapshot=snapshot,
        phase=phase,
    )
