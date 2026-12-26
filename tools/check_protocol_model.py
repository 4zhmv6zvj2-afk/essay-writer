"""Exhaustive BFS model checker and drift-sync guard for docs/specs/workflow_protocol.tla."""

from __future__ import annotations

import argparse
import ast
import re
import sys
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

ROOT = Path(__file__).resolve().parents[1]
TLA_REL = Path("docs/specs/workflow_protocol.tla")
FSM_MODELS_REL = Path("src/essay_writer/engine/fsm_models.py")
TRANSACTIONS_REL = Path("src/essay_writer/mcp/transactions.py")
CONFIRM_MW_REL = Path("src/essay_writer/mcp/confirm_mw.py")
TX_FALLBACK_REL = Path("src/essay_writer/mcp/tx_fallback.py")

MODEL_PHASES: frozenset[str] = frozenset(
    {
        "INGEST_CONTRACT",
        "EVIDENCE_GRAPH",
        "MICRO_SHEET_AND_DRAFTING",
        "VERIFY_AND_REVISE",
        "COMPILE",
        "COMPLETE",
    }
)
MODEL_PENDING_KINDS: frozenset[str] = frozenset(
    {
        "commit_section",
        "approve_plan",
        "writing_sheet_import",
        "writing_sheet_skip",
        "approve_draft",
        "delete_project",
        "restore_backup",
    }
)
MODEL_LEDGER_DIRS: frozenset[str] = frozenset(
    {
        ".pending-rollforward",
        ".pending-module-delete",
        ".pending-chat-fallback",
    }
)

PLAN_SHAS: frozenset[str] = frozenset({"p1", "p2"})
IR_SHAS: frozenset[str] = frozenset({"none", "r1", "r2"})
SHEET_STATUSES: frozenset[str] = frozenset({"pending", "imported", "skipped"})
VERDICT_STATUSES: frozenset[str] = frozenset({"NONE", "PASS", "REVISE"})
VERDICT_ACTORS: frozenset[str] = frozenset({"NONE", "reviewer", "writer"})
CONFIRM_MODES: frozenset[str] = frozenset({"NONE", "elicitation", "chat_fallback"})

_TLA_SET_RE_TEMPLATE = r"(?ms)^{name}\s*==\s*\{{(.*?)\}}"
_TLA_QUOTED_RE = re.compile(r'"([^"]+)"')
_LEDGER_CONST_NAMES: dict[Path, tuple[str, ...]] = {
    CONFIRM_MW_REL: ("_ROLL_FORWARD_PENDING_DIRNAME", "_MODULE_DELETE_PENDING_DIRNAME"),
    TX_FALLBACK_REL: ("_CHAT_FALLBACK_DIRNAME",),
}


class State(NamedTuple):
    active_ver: int
    phase: str
    has_contract: bool
    has_evidence_plan: bool
    plan_sha: str
    approved_plan_sha: str
    sheet_status: str
    sheet_plan_sha: str
    sheet_import_valid: bool
    ir_sha: str
    verdict_status: str
    verdict_ir_sha: str
    verdict_actor: str
    draft_approved_ir_sha: str
    compiled: bool
    archived: bool
    v1_ir_sha: str
    v1_archived_ir_sha: str
    pending_kind: str
    pending_plan_sha: str
    pending_ir_sha: str
    confirmation_mode: str
    fallback_marker: bool
    roll_forward_pending: bool
    module_delete_pending: bool
    backup_exists: bool


INIT_STATE = State(
    active_ver=1,
    phase="INGEST_CONTRACT",
    has_contract=False,
    has_evidence_plan=False,
    plan_sha="p1",
    approved_plan_sha="none",
    sheet_status="pending",
    sheet_plan_sha="none",
    sheet_import_valid=True,
    ir_sha="none",
    verdict_status="NONE",
    verdict_ir_sha="none",
    verdict_actor="NONE",
    draft_approved_ir_sha="none",
    compiled=False,
    archived=False,
    v1_ir_sha="none",
    v1_archived_ir_sha="none",
    pending_kind="NONE",
    pending_plan_sha="none",
    pending_ir_sha="none",
    confirmation_mode="NONE",
    fallback_marker=False,
    roll_forward_pending=False,
    module_delete_pending=False,
    backup_exists=False,
)


def _no_pending(s: State) -> bool:
    return s.pending_kind == "NONE" and not s.roll_forward_pending and not s.module_delete_pending


def _is_archived_active(s: State) -> bool:
    return s.archived and s.active_ver == 1


def _derived_phase(
    *,
    has_contract: bool,
    has_evidence_plan: bool,
    plan_sha: str,
    approved_plan_sha: str,
    ir_sha: str,
    verdict_status: str,
    verdict_ir_sha: str,
    verdict_actor: str,
    draft_approved_ir_sha: str,
    compiled: bool,
    archived_active: bool,
) -> str:
    if archived_active:
        return "COMPLETE"
    if not has_contract:
        return "INGEST_CONTRACT"
    if not has_evidence_plan or approved_plan_sha != plan_sha:
        return "EVIDENCE_GRAPH"
    if ir_sha == "none":
        return "MICRO_SHEET_AND_DRAFTING"
    if (
        verdict_status != "PASS"
        or verdict_ir_sha != ir_sha
        or verdict_actor != "reviewer"
        or draft_approved_ir_sha != ir_sha
    ):
        return "VERIFY_AND_REVISE"
    return "COMPLETE" if compiled else "COMPILE"


def _phase_for(s: State) -> str:
    return _derived_phase(
        has_contract=s.has_contract,
        has_evidence_plan=s.has_evidence_plan,
        plan_sha=s.plan_sha,
        approved_plan_sha=s.approved_plan_sha,
        ir_sha=s.ir_sha,
        verdict_status=s.verdict_status,
        verdict_ir_sha=s.verdict_ir_sha,
        verdict_actor=s.verdict_actor,
        draft_approved_ir_sha=s.draft_approved_ir_sha,
        compiled=s.compiled,
        archived_active=_is_archived_active(s),
    )


def _clear_pending(s: State) -> State:
    return s._replace(
        pending_kind="NONE",
        pending_plan_sha="none",
        pending_ir_sha="none",
        confirmation_mode="NONE",
        fallback_marker=False,
    )


def _can_stage(s: State, kind: str) -> bool:
    if kind == "approve_plan":
        return s.has_evidence_plan and s.approved_plan_sha != s.plan_sha
    if kind in {"writing_sheet_import", "writing_sheet_skip"}:
        return s.approved_plan_sha == s.plan_sha and s.sheet_status == "pending"
    if kind == "commit_section":
        return (
            s.approved_plan_sha == s.plan_sha
            and s.sheet_status != "pending"
            and s.ir_sha != "r2"
            and not s.compiled
        )
    if kind == "approve_draft":
        return (
            s.approved_plan_sha == s.plan_sha
            and s.verdict_status == "PASS"
            and s.verdict_ir_sha == s.ir_sha
            and s.verdict_actor == "reviewer"
            and s.draft_approved_ir_sha != s.ir_sha
            and s.ir_sha != "none"
        )
    if kind == "delete_project":
        return s.has_contract and not s.compiled
    if kind == "restore_backup":
        return s.backup_exists
    return False


def _next_transitions(s: State) -> Iterator[tuple[str, State]]:
    archived_active = _is_archived_active(s)
    no_pending = _no_pending(s)

    if not archived_active and no_pending:
        if not s.has_contract:
            yield ("IngestContract", s._replace(has_contract=True, phase="EVIDENCE_GRAPH"))
        elif not s.has_evidence_plan:
            yield ("SaveEvidencePlan", s._replace(has_evidence_plan=True, phase="EVIDENCE_GRAPH"))

    if not archived_active and s.has_evidence_plan and s.plan_sha == "p1" and not s.compiled:
        updated = s._replace(plan_sha="p2")
        yield ("UpdatePlanHash", updated._replace(phase=_phase_for(updated)))

    if not archived_active and no_pending:
        for kind in MODEL_PENDING_KINDS:
            if not _can_stage(s, kind):
                continue
            for mode in ("elicitation", "chat_fallback"):
                yield (
                    f"StagePending({kind},{mode})",
                    s._replace(
                        pending_kind=kind,
                        pending_plan_sha=s.plan_sha,
                        pending_ir_sha=s.ir_sha,
                        confirmation_mode=mode,
                        fallback_marker=(mode == "chat_fallback"),
                    ),
                )

    if s.pending_kind != "NONE":
        if s.confirmation_mode == "chat_fallback":
            yield (
                "RestageWithElicitation",
                s._replace(confirmation_mode="elicitation", fallback_marker=False),
            )
        yield ("DiscardPending", _clear_pending(s))

    if not archived_active and s.pending_kind == "approve_plan":
        if s.pending_plan_sha == s.plan_sha and s.pending_ir_sha == s.ir_sha:
            updated = _clear_pending(s._replace(approved_plan_sha=s.plan_sha))
            yield ("ConfirmApprovePlan", updated._replace(phase=_phase_for(updated)))

    if not archived_active and s.pending_kind == "writing_sheet_import":
        if (
            s.approved_plan_sha == s.plan_sha
            and s.pending_plan_sha == s.plan_sha
            and s.pending_ir_sha == s.ir_sha
        ):
            yield (
                "ConfirmWritingSheetImport",
                _clear_pending(
                    s._replace(
                        sheet_status="imported",
                        sheet_plan_sha=s.plan_sha,
                        sheet_import_valid=True,
                    )
                ),
            )

    if not archived_active and s.pending_kind == "writing_sheet_skip":
        if (
            s.approved_plan_sha == s.plan_sha
            and s.pending_plan_sha == s.plan_sha
            and s.pending_ir_sha == s.ir_sha
        ):
            yield ("ConfirmWritingSheetSkip", _clear_pending(s._replace(sheet_status="skipped")))

    if not archived_active and s.pending_kind == "commit_section":
        if s.pending_ir_sha == s.ir_sha and s.approved_plan_sha == s.plan_sha:
            next_ir = "r1" if s.ir_sha == "none" else "r2"
            updated = _clear_pending(
                s._replace(
                    ir_sha=next_ir,
                    v1_ir_sha=next_ir if s.active_ver == 1 else s.v1_ir_sha,
                    verdict_status="NONE",
                    verdict_ir_sha="none",
                    verdict_actor="NONE",
                    draft_approved_ir_sha="none",
                    compiled=False,
                    backup_exists=True,
                )
            )
            yield ("ConfirmCommitSection", updated._replace(phase=_phase_for(updated)))

    if not archived_active and s.pending_kind == "approve_draft":
        if (
            s.pending_ir_sha == s.ir_sha
            and s.ir_sha != "none"
            and s.approved_plan_sha == s.plan_sha
            and s.verdict_status == "PASS"
            and s.verdict_ir_sha == s.ir_sha
            and s.verdict_actor == "reviewer"
        ):
            updated = _clear_pending(s._replace(draft_approved_ir_sha=s.ir_sha))
            yield ("ConfirmApproveDraft", updated._replace(phase=_phase_for(updated)))

    if not archived_active and s.pending_kind == "delete_project" and s.pending_ir_sha == s.ir_sha:
        yield (
            "ConfirmDeleteProject",
            _clear_pending(
                s._replace(
                    has_contract=False,
                    has_evidence_plan=False,
                    plan_sha="p1",
                    approved_plan_sha="none",
                    sheet_status="pending",
                    sheet_plan_sha="none",
                    sheet_import_valid=True,
                    ir_sha="none",
                    v1_ir_sha="none" if s.active_ver == 1 else s.v1_ir_sha,
                    verdict_status="NONE",
                    verdict_ir_sha="none",
                    verdict_actor="NONE",
                    draft_approved_ir_sha="none",
                    compiled=False,
                    backup_exists=False,
                    phase="INGEST_CONTRACT",
                )
            ),
        )

    if not archived_active and s.pending_kind == "restore_backup" and s.pending_ir_sha == s.ir_sha:
        updated = _clear_pending(
            s._replace(
                approved_plan_sha="none",
                sheet_status="pending",
                sheet_plan_sha="none",
                sheet_import_valid=True,
                verdict_status="NONE",
                verdict_ir_sha="none",
                verdict_actor="NONE",
                draft_approved_ir_sha="none",
                compiled=False,
            )
        )
        yield ("ConfirmRestoreBackup", updated._replace(phase=_phase_for(updated)))

    if not archived_active and s.ir_sha != "none" and s.approved_plan_sha == s.plan_sha:
        for outcome in ("PASS", "REVISE"):
            revise = outcome == "REVISE"
            updated = s._replace(
                verdict_status=outcome,
                verdict_ir_sha=s.ir_sha,
                verdict_actor="reviewer",
                draft_approved_ir_sha="none" if revise else s.draft_approved_ir_sha,
                compiled=False if revise else s.compiled,
            )
            yield (
                f"ReviewerRecordVerdict({outcome})",
                updated._replace(phase=_phase_for(updated)),
            )

    if (
        not archived_active
        and no_pending
        and s.has_contract
        and s.has_evidence_plan
        and s.approved_plan_sha == s.plan_sha
        and s.ir_sha != "none"
        and s.verdict_status == "PASS"
        and s.verdict_ir_sha == s.ir_sha
        and s.verdict_actor == "reviewer"
        and s.draft_approved_ir_sha == s.ir_sha
        and not s.compiled
    ):
        yield ("CompileDeliverables", s._replace(compiled=True, phase="COMPLETE"))

    if s.active_ver == 1 and not s.archived and s.compiled and no_pending:
        yield (
            "ArchiveV1",
            s._replace(archived=True, v1_archived_ir_sha=s.v1_ir_sha, phase="COMPLETE"),
        )

    if archived_active and no_pending:
        for mode in ("elicitation", "chat_fallback"):
            yield (
                f"StageRollForward({mode})",
                s._replace(
                    roll_forward_pending=True,
                    pending_ir_sha=s.v1_ir_sha,
                    confirmation_mode=mode,
                    fallback_marker=(mode == "chat_fallback"),
                ),
            )
            yield (
                f"StageModuleDelete({mode})",
                s._replace(
                    module_delete_pending=True,
                    pending_ir_sha=s.v1_ir_sha,
                    confirmation_mode=mode,
                    fallback_marker=(mode == "chat_fallback"),
                ),
            )

    if s.roll_forward_pending:
        cleared = s._replace(
            roll_forward_pending=False,
            confirmation_mode="NONE",
            fallback_marker=False,
            pending_ir_sha="none",
        )
        yield ("ResolveRollForward(discard)", cleared)
        yield (
            "ResolveRollForward(confirm)",
            cleared._replace(
                active_ver=2,
                approved_plan_sha="none",
                sheet_status="pending",
                sheet_plan_sha="none",
                sheet_import_valid=True,
                ir_sha="none",
                verdict_status="NONE",
                verdict_ir_sha="none",
                verdict_actor="NONE",
                draft_approved_ir_sha="none",
                compiled=False,
                backup_exists=False,
                phase="EVIDENCE_GRAPH",
            ),
        )

    if s.module_delete_pending:
        yield (
            "ResolveModuleDelete",
            s._replace(
                module_delete_pending=False,
                confirmation_mode="NONE",
                fallback_marker=False,
                pending_ir_sha="none",
            ),
        )


def _inv_type_ok(s: State) -> bool:
    return (
        s.active_ver in {1, 2}
        and s.phase in MODEL_PHASES
        and isinstance(s.has_contract, bool)
        and isinstance(s.has_evidence_plan, bool)
        and s.plan_sha in PLAN_SHAS
        and s.approved_plan_sha in (PLAN_SHAS | {"none"})
        and s.sheet_status in SHEET_STATUSES
        and s.sheet_plan_sha in (PLAN_SHAS | {"none"})
        and isinstance(s.sheet_import_valid, bool)
        and s.ir_sha in IR_SHAS
        and s.verdict_status in VERDICT_STATUSES
        and s.verdict_ir_sha in IR_SHAS
        and s.verdict_actor in VERDICT_ACTORS
        and s.draft_approved_ir_sha in IR_SHAS
        and isinstance(s.compiled, bool)
        and isinstance(s.archived, bool)
        and s.v1_ir_sha in IR_SHAS
        and s.v1_archived_ir_sha in IR_SHAS
        and s.pending_kind in (MODEL_PENDING_KINDS | {"NONE"})
        and s.pending_plan_sha in (PLAN_SHAS | {"none"})
        and s.pending_ir_sha in IR_SHAS
        and s.confirmation_mode in CONFIRM_MODES
        and isinstance(s.fallback_marker, bool)
        and isinstance(s.roll_forward_pending, bool)
        and isinstance(s.module_delete_pending, bool)
        and isinstance(s.backup_exists, bool)
    )


def _inv_no_unapproved_compile(s: State) -> bool:
    return not s.compiled or (
        s.has_contract
        and s.has_evidence_plan
        and s.approved_plan_sha == s.plan_sha
        and s.ir_sha != "none"
        and s.draft_approved_ir_sha == s.ir_sha
        and s.verdict_status == "PASS"
    )


def _inv_no_stale_verdict_compile(s: State) -> bool:
    return not s.compiled or (
        s.verdict_status == "PASS" and s.verdict_ir_sha == s.ir_sha and s.ir_sha != "none"
    )


def _inv_no_stale_plan_sheet_import(s: State) -> bool:
    return s.sheet_status != "imported" or (s.sheet_plan_sha != "none" and s.sheet_import_valid)


def _inv_archived_never_mutates(s: State) -> bool:
    return not s.archived or s.v1_ir_sha == s.v1_archived_ir_sha


def _inv_no_orphaned_fallback_after_resolve(s: State) -> bool:
    return not _no_pending(s) or not s.fallback_marker


def _inv_writer_never_seals_verdict(s: State) -> bool:
    return s.verdict_status == "NONE" or s.verdict_actor == "reviewer"


INVARIANTS: tuple[tuple[str, Callable[[State], bool]], ...] = (
    ("TypeOK", _inv_type_ok),
    ("NoUnapprovedCompile", _inv_no_unapproved_compile),
    ("NoStaleVerdictCompile", _inv_no_stale_verdict_compile),
    ("NoStalePlanSheetImport", _inv_no_stale_plan_sheet_import),
    ("ArchivedNeverMutates", _inv_archived_never_mutates),
    ("NoOrphanedFallbackAfterResolve", _inv_no_orphaned_fallback_after_resolve),
    ("WriterNeverSealsVerdict", _inv_writer_never_seals_verdict),
)


@dataclass(frozen=True)
class ModelCheckResult:
    states_explored: int
    transitions_checked: int
    invariants_checked: tuple[str, ...]
    elapsed_seconds: float
    violation_invariant: str | None = None
    counterexample_trace: tuple[tuple[str, State], ...] = ()


def _reconstruct_trace(
    parents: dict[State, tuple[State, str] | None],
    target: State,
) -> tuple[tuple[str, State], ...]:
    steps: list[tuple[str, State]] = []
    cur: State | None = target
    while cur is not None:
        link = parents[cur]
        if link is None:
            steps.append(("Init", cur))
            break
        prev, action = link
        steps.append((action, cur))
        cur = prev
    steps.reverse()
    return tuple(steps)


def check_protocol_model(
    *,
    extra_transitions: Sequence[Callable[[State], Iterable[tuple[str, State]]]] = (),
) -> ModelCheckResult:
    started = time.perf_counter()
    inv_names = tuple(name for name, _ in INVARIANTS)
    queue: deque[State] = deque([INIT_STATE])
    parents: dict[State, tuple[State, str] | None] = {INIT_STATE: None}
    transitions_checked = 0

    for inv_name, inv_fn in INVARIANTS:
        if not inv_fn(INIT_STATE):
            return ModelCheckResult(
                states_explored=1,
                transitions_checked=0,
                invariants_checked=inv_names,
                elapsed_seconds=time.perf_counter() - started,
                violation_invariant=inv_name,
                counterexample_trace=(("Init", INIT_STATE),),
            )

    while queue:
        state = queue.popleft()
        candidates: list[tuple[str, State]] = list(_next_transitions(state))
        for hook in extra_transitions:
            candidates.extend(hook(state))
        for action, nxt in candidates:
            transitions_checked += 1
            if nxt in parents:
                continue
            parents[nxt] = (state, action)
            for inv_name, inv_fn in INVARIANTS:
                if not inv_fn(nxt):
                    return ModelCheckResult(
                        states_explored=len(parents),
                        transitions_checked=transitions_checked,
                        invariants_checked=inv_names,
                        elapsed_seconds=time.perf_counter() - started,
                        violation_invariant=inv_name,
                        counterexample_trace=_reconstruct_trace(parents, nxt),
                    )
            queue.append(nxt)

    return ModelCheckResult(
        states_explored=len(parents),
        transitions_checked=transitions_checked,
        invariants_checked=inv_names,
        elapsed_seconds=time.perf_counter() - started,
    )


def _extract_tla_set(tla_text: str, name: str) -> set[str]:
    match = re.search(_TLA_SET_RE_TEMPLATE.format(name=re.escape(name)), tla_text)
    if match is None:
        return set()
    return set(_TLA_QUOTED_RE.findall(match.group(1)))


def _extract_phase_enum_values(fsm_path: Path) -> set[str]:
    tree = ast.parse(fsm_path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ClassDef) and node.name == "Phase":
            values: set[str] = set()
            for stmt in node.body:
                if (
                    isinstance(stmt, ast.Assign)
                    and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and isinstance(stmt.value, ast.Constant)
                    and isinstance(stmt.value.value, str)
                ):
                    values.add(stmt.value.value)
            return values
    return set()


def _extract_execute_confirmed_kinds(tx_path: Path) -> set[str]:
    tree = ast.parse(tx_path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == "execute_confirmed_payload":
            kinds: set[str] = set()
            for sub in ast.walk(node):
                if (
                    isinstance(sub, ast.Compare)
                    and len(sub.ops) == 1
                    and isinstance(sub.ops[0], ast.Eq)
                    and isinstance(sub.left, ast.Name)
                    and sub.left.id == "kind"
                    and isinstance(sub.comparators[0], ast.Constant)
                    and isinstance(sub.comparators[0].value, str)
                ):
                    kinds.add(sub.comparators[0].value)
            return kinds
    return set()


def _extract_module_str_constants(py_path: Path, names: tuple[str, ...]) -> set[str]:
    tree = ast.parse(py_path.read_text(encoding="utf-8"))
    wanted = set(names)
    found: set[str] = set()
    for node in tree.body:
        target_name: str | None = None
        value: ast.expr | None = None
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            target_name = node.target.id
            value = node.value
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            if isinstance(node.targets[0], ast.Name):
                target_name = node.targets[0].id
                value = node.value
        if (
            target_name in wanted
            and isinstance(value, ast.Constant)
            and isinstance(value.value, str)
        ):
            found.add(value.value)
    return found


def check_drift(*, repo_root: Path = ROOT) -> list[str]:
    errors: list[str] = []
    tla_path = repo_root / TLA_REL
    fsm_path = repo_root / FSM_MODELS_REL
    tx_path = repo_root / TRANSACTIONS_REL

    if not tla_path.is_file():
        return [
            f"missing {TLA_REL}: restore docs/specs/workflow_protocol.tla and re-run "
            "tools/check_protocol_model.py"
        ]
    tla_text = tla_path.read_text(encoding="utf-8")

    if not fsm_path.is_file():
        errors.append(
            f"missing {FSM_MODELS_REL}: provide src/essay_writer/engine/fsm_models.py "
            "for Phase enum AST drift checks"
        )
    else:
        live_phases = _extract_phase_enum_values(fsm_path)
        tla_phases = _extract_tla_set(tla_text, "Phases")
        if tla_phases != live_phases:
            errors.append(
                f"Phases drift between {FSM_MODELS_REL}:Phase {sorted(live_phases)} and "
                f"{TLA_REL} {sorted(tla_phases)}: update Phases in docs/specs/workflow_protocol.tla"
            )
        if MODEL_PHASES != live_phases:
            errors.append(
                f"MODEL_PHASES drift between {FSM_MODELS_REL}:Phase {sorted(live_phases)} and "
                f"tools/check_protocol_model.py {sorted(MODEL_PHASES)}: update MODEL_PHASES"
            )

    if not tx_path.is_file():
        errors.append(
            f"missing {TRANSACTIONS_REL}: provide src/essay_writer/mcp/transactions.py "
            "for execute_confirmed_payload AST drift checks"
        )
    else:
        live_kinds = _extract_execute_confirmed_kinds(tx_path)
        tla_kinds = _extract_tla_set(tla_text, "PendingKinds")
        if tla_kinds != live_kinds:
            errors.append(
                f"PendingKinds drift between {TRANSACTIONS_REL}:execute_confirmed_payload "
                f"{sorted(live_kinds)} and {TLA_REL} {sorted(tla_kinds)}: "
                "update PendingKinds in docs/specs/workflow_protocol.tla"
            )
        if MODEL_PENDING_KINDS != live_kinds:
            errors.append(
                f"MODEL_PENDING_KINDS drift between {TRANSACTIONS_REL}:execute_confirmed_payload "
                f"{sorted(live_kinds)} and tools/check_protocol_model.py "
                f"{sorted(MODEL_PENDING_KINDS)}: update MODEL_PENDING_KINDS"
            )

    live_ledgers: set[str] = set()
    for rel_path, const_names in _LEDGER_CONST_NAMES.items():
        source_path = repo_root / rel_path
        if not source_path.is_file():
            errors.append(f"missing {rel_path}: provide {rel_path} for ledger dirname drift checks")
            continue
        live_ledgers.update(_extract_module_str_constants(source_path, const_names))

    tla_ledgers = _extract_tla_set(tla_text, "LedgerDirs")
    if tla_ledgers != live_ledgers:
        errors.append(
            f"LedgerDirs drift between confirm_mw.py/tx_fallback.py {sorted(live_ledgers)} and "
            f"{TLA_REL} {sorted(tla_ledgers)}: update LedgerDirs in "
            "docs/specs/workflow_protocol.tla"
        )
    if MODEL_LEDGER_DIRS != live_ledgers:
        errors.append(
            f"MODEL_LEDGER_DIRS drift between confirm_mw.py/tx_fallback.py {sorted(live_ledgers)} "
            f"and tools/check_protocol_model.py {sorted(MODEL_LEDGER_DIRS)}: "
            "update MODEL_LEDGER_DIRS"
        )
    for dirname in sorted(live_ledgers):
        if dirname not in tla_text:
            errors.append(
                f"{TLA_REL} is missing verbatim ledger dirname {dirname!r}: "
                "add it to docs/specs/workflow_protocol.tla"
            )

    return errors


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--repo-root",
        type=Path,
        default=ROOT,
        help="Repository root containing docs/specs/workflow_protocol.tla and src/ files",
    )
    args = parser.parse_args(argv)

    drift_errors = check_drift(repo_root=args.repo_root)
    if drift_errors:
        for err in drift_errors:
            print(f"drift error: {err}", file=sys.stderr)
        return 1

    result = check_protocol_model()
    if result.violation_invariant is not None:
        print(
            f"model violation: {result.violation_invariant} "
            f"after exploring {result.states_explored} states",
            file=sys.stderr,
        )
        for step_idx, (action, state) in enumerate(result.counterexample_trace):
            print(f"  {step_idx}: {action} -> {state}", file=sys.stderr)
        return 1

    print(
        f"protocol model ok ({result.states_explored} reachable states, "
        f"{len(result.invariants_checked)} invariants, drift checks ok)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
