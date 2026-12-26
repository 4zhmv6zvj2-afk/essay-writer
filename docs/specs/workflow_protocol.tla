--------------------------- MODULE workflow_protocol ---------------------------
EXTENDS Naturals, FiniteSets, Sequences

(*
  Formal protocol blueprint for essay-writer vNext.

  Models:
  - Canonical 5-phase + COMPLETE state machine (fsm_models.Phase)
  - All pending_tx payload kinds (transactions.execute_confirmed_payload)
  - Out-of-band workspace ledgers (.pending-rollforward, .pending-module-delete,
    .pending-chat-fallback)
  - Stops 1-4 confirmations, symbolic hash bindings (plan_sha, ir_sha),
    elicitation vs. chat-fallback resolution, reviewer-only verdict sealing,
    version archive immutability, V1 -> V2 roll-forward, and backup restore.
*)

Phases == {
    "INGEST_CONTRACT",
    "EVIDENCE_GRAPH",
    "MICRO_SHEET_AND_DRAFTING",
    "VERIFY_AND_REVISE",
    "COMPILE",
    "COMPLETE"
}

PendingKinds == {
    "commit_section",
    "approve_plan",
    "writing_sheet_import",
    "writing_sheet_skip",
    "approve_draft",
    "delete_project",
    "restore_backup"
}

LedgerDirs == {
    ".pending-rollforward",
    ".pending-module-delete",
    ".pending-chat-fallback"
}

PlanShas == {"p1", "p2"}
IrShas == {"none", "r1", "r2"}
SheetStatuses == {"pending", "imported", "skipped"}
VerdictStatuses == {"NONE", "PASS", "REVISE"}
VerdictActors == {"NONE", "reviewer", "writer"}
ConfirmModes == {"NONE", "elicitation", "chat_fallback"}

VARIABLES
    active_ver,
    phase,
    has_contract,
    has_evidence_plan,
    plan_sha,
    approved_plan_sha,
    sheet_status,
    sheet_plan_sha,
    sheet_import_valid,
    ir_sha,
    verdict_status,
    verdict_ir_sha,
    verdict_actor,
    draft_approved_ir_sha,
    compiled,
    archived,
    v1_ir_sha,
    v1_archived_ir_sha,
    pending_kind,
    pending_plan_sha,
    pending_ir_sha,
    confirmation_mode,
    fallback_marker,
    roll_forward_pending,
    module_delete_pending,
    backup_exists

vars == <<
    active_ver, phase, has_contract, has_evidence_plan, plan_sha,
    approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
    ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
    draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
    pending_kind, pending_plan_sha, pending_ir_sha, confirmation_mode,
    fallback_marker, roll_forward_pending, module_delete_pending, backup_exists
>>

NoPending ==
    pending_kind = "NONE" /\ ~roll_forward_pending /\ ~module_delete_pending

IsArchivedActive ==
    archived /\ active_ver = 1

ClearPendingTx ==
    /\ pending_kind' = "NONE"
    /\ pending_plan_sha' = "none"
    /\ pending_ir_sha' = "none"
    /\ confirmation_mode' = "NONE"
    /\ fallback_marker' = FALSE

DerivedPhase(c, ep, psha, apsha, ir, vs, vir, vair, dir, comp, arch) ==
    IF arch THEN "COMPLETE"
    ELSE IF ~c THEN "INGEST_CONTRACT"
    ELSE IF ~ep \/ apsha # psha THEN "EVIDENCE_GRAPH"
    ELSE IF ir = "none" THEN "MICRO_SHEET_AND_DRAFTING"
    ELSE IF vs # "PASS" \/ vir # ir \/ vair # "reviewer" \/ dir # ir THEN "VERIFY_AND_REVISE"
    ELSE IF comp THEN "COMPLETE"
    ELSE "COMPILE"

Init ==
    /\ active_ver = 1
    /\ phase = "INGEST_CONTRACT"
    /\ has_contract = FALSE
    /\ has_evidence_plan = FALSE
    /\ plan_sha = "p1"
    /\ approved_plan_sha = "none"
    /\ sheet_status = "pending"
    /\ sheet_plan_sha = "none"
    /\ sheet_import_valid = TRUE
    /\ ir_sha = "none"
    /\ verdict_status = "NONE"
    /\ verdict_ir_sha = "none"
    /\ verdict_actor = "NONE"
    /\ draft_approved_ir_sha = "none"
    /\ compiled = FALSE
    /\ archived = FALSE
    /\ v1_ir_sha = "none"
    /\ v1_archived_ir_sha = "none"
    /\ pending_kind = "NONE"
    /\ pending_plan_sha = "none"
    /\ pending_ir_sha = "none"
    /\ confirmation_mode = "NONE"
    /\ fallback_marker = FALSE
    /\ roll_forward_pending = FALSE
    /\ module_delete_pending = FALSE
    /\ backup_exists = FALSE

IngestContract ==
    /\ ~IsArchivedActive
    /\ ~has_contract
    /\ NoPending
    /\ has_contract' = TRUE
    /\ phase' = "EVIDENCE_GRAPH"
    /\ UNCHANGED <<
        active_ver, has_evidence_plan, plan_sha, approved_plan_sha,
        sheet_status, sheet_plan_sha, sheet_import_valid, ir_sha,
        verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha,
        compiled, archived, v1_ir_sha, v1_archived_ir_sha, pending_kind,
        pending_plan_sha, pending_ir_sha, confirmation_mode, fallback_marker,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

SaveEvidencePlan ==
    /\ ~IsArchivedActive
    /\ has_contract
    /\ ~has_evidence_plan
    /\ NoPending
    /\ has_evidence_plan' = TRUE
    /\ phase' = "EVIDENCE_GRAPH"
    /\ UNCHANGED <<
        active_ver, has_contract, plan_sha, approved_plan_sha,
        sheet_status, sheet_plan_sha, sheet_import_valid, ir_sha,
        verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha,
        compiled, archived, v1_ir_sha, v1_archived_ir_sha, pending_kind,
        pending_plan_sha, pending_ir_sha, confirmation_mode, fallback_marker,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

UpdatePlanHash ==
    /\ ~IsArchivedActive
    /\ has_evidence_plan
    /\ plan_sha = "p1"
    /\ ~compiled
    /\ plan_sha' = "p2"
    /\ phase' = DerivedPhase(has_contract, has_evidence_plan, "p2", approved_plan_sha, ir_sha, verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha, compiled, IsArchivedActive)
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, approved_plan_sha,
        sheet_status, sheet_plan_sha, sheet_import_valid, ir_sha,
        verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha,
        compiled, archived, v1_ir_sha, v1_archived_ir_sha, pending_kind,
        pending_plan_sha, pending_ir_sha, confirmation_mode, fallback_marker,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

StagePending(kind, mode) ==
    /\ ~IsArchivedActive
    /\ NoPending
    /\ mode \in {"elicitation", "chat_fallback"}
    /\ \/ (kind = "approve_plan" /\ has_evidence_plan /\ approved_plan_sha # plan_sha)
       \/ (kind = "writing_sheet_import" /\ approved_plan_sha = plan_sha /\ sheet_status = "pending")
       \/ (kind = "writing_sheet_skip" /\ approved_plan_sha = plan_sha /\ sheet_status = "pending")
       \/ (kind = "commit_section" /\ approved_plan_sha = plan_sha /\ sheet_status # "pending" /\ ir_sha # "r2" /\ ~compiled)
       \/ (kind = "approve_draft" /\ approved_plan_sha = plan_sha /\ verdict_status = "PASS" /\ verdict_ir_sha = ir_sha /\ verdict_actor = "reviewer" /\ draft_approved_ir_sha # ir_sha /\ ir_sha # "none")
       \/ (kind = "delete_project" /\ has_contract /\ ~compiled)
       \/ (kind = "restore_backup" /\ backup_exists)
    /\ pending_kind' = kind
    /\ pending_plan_sha' = plan_sha
    /\ pending_ir_sha' = ir_sha
    /\ confirmation_mode' = mode
    /\ fallback_marker' = (mode = "chat_fallback")
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

RestageWithElicitation ==
    /\ pending_kind # "NONE"
    /\ confirmation_mode = "chat_fallback"
    /\ confirmation_mode' = "elicitation"
    /\ fallback_marker' = FALSE
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        pending_kind, pending_plan_sha, pending_ir_sha,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

DiscardPending ==
    /\ pending_kind # "NONE"
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

ConfirmApprovePlan ==
    /\ ~IsArchivedActive
    /\ pending_kind = "approve_plan"
    /\ pending_plan_sha = plan_sha
    /\ pending_ir_sha = ir_sha
    /\ approved_plan_sha' = plan_sha
    /\ phase' = DerivedPhase(has_contract, has_evidence_plan, plan_sha, plan_sha, ir_sha, verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha, compiled, IsArchivedActive)
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha,
        sheet_status, sheet_plan_sha, sheet_import_valid, ir_sha,
        verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha,
        compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

ConfirmWritingSheetImport ==
    /\ ~IsArchivedActive
    /\ pending_kind = "writing_sheet_import"
    /\ approved_plan_sha = plan_sha
    /\ pending_plan_sha = plan_sha
    /\ pending_ir_sha = ir_sha
    /\ sheet_status' = "imported"
    /\ sheet_plan_sha' = plan_sha
    /\ sheet_import_valid' = TRUE
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, ir_sha, verdict_status, verdict_ir_sha,
        verdict_actor, draft_approved_ir_sha, compiled, archived,
        v1_ir_sha, v1_archived_ir_sha, roll_forward_pending,
        module_delete_pending, backup_exists
    >>

ConfirmWritingSheetSkip ==
    /\ ~IsArchivedActive
    /\ pending_kind = "writing_sheet_skip"
    /\ approved_plan_sha = plan_sha
    /\ pending_plan_sha = plan_sha
    /\ pending_ir_sha = ir_sha
    /\ sheet_status' = "skipped"
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_plan_sha, sheet_import_valid, ir_sha,
        verdict_status, verdict_ir_sha, verdict_actor, draft_approved_ir_sha,
        compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

ConfirmCommitSection ==
    /\ ~IsArchivedActive
    /\ pending_kind = "commit_section"
    /\ pending_ir_sha = ir_sha
    /\ approved_plan_sha = plan_sha
    /\ LET next_ir == IF ir_sha = "none" THEN "r1" ELSE "r2" IN
       /\ ir_sha' = next_ir
       /\ v1_ir_sha' = IF active_ver = 1 THEN next_ir ELSE v1_ir_sha
       /\ verdict_status' = "NONE"
       /\ verdict_ir_sha' = "none"
       /\ verdict_actor' = "NONE"
       /\ draft_approved_ir_sha' = "none"
       /\ compiled' = FALSE
       /\ backup_exists' = TRUE
       /\ phase' = DerivedPhase(has_contract, has_evidence_plan, plan_sha, approved_plan_sha, next_ir, "NONE", "none", "NONE", "none", FALSE, IsArchivedActive)
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        archived, v1_archived_ir_sha, roll_forward_pending, module_delete_pending
    >>

ConfirmApproveDraft ==
    /\ ~IsArchivedActive
    /\ pending_kind = "approve_draft"
    /\ pending_ir_sha = ir_sha
    /\ ir_sha # "none"
    /\ approved_plan_sha = plan_sha
    /\ verdict_status = "PASS"
    /\ verdict_ir_sha = ir_sha
    /\ verdict_actor = "reviewer"
    /\ draft_approved_ir_sha' = ir_sha
    /\ phase' = DerivedPhase(has_contract, has_evidence_plan, plan_sha, approved_plan_sha, ir_sha, verdict_status, verdict_ir_sha, verdict_actor, ir_sha, compiled, IsArchivedActive)
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor, compiled,
        archived, v1_ir_sha, v1_archived_ir_sha, roll_forward_pending,
        module_delete_pending, backup_exists
    >>

ConfirmDeleteProject ==
    /\ ~IsArchivedActive
    /\ pending_kind = "delete_project"
    /\ pending_ir_sha = ir_sha
    /\ has_contract' = FALSE
    /\ has_evidence_plan' = FALSE
    /\ plan_sha' = "p1"
    /\ approved_plan_sha' = "none"
    /\ sheet_status' = "pending"
    /\ sheet_plan_sha' = "none"
    /\ sheet_import_valid' = TRUE
    /\ ir_sha' = "none"
    /\ v1_ir_sha' = IF active_ver = 1 THEN "none" ELSE v1_ir_sha
    /\ verdict_status' = "NONE"
    /\ verdict_ir_sha' = "none"
    /\ verdict_actor' = "NONE"
    /\ draft_approved_ir_sha' = "none"
    /\ compiled' = FALSE
    /\ backup_exists' = FALSE
    /\ phase' = "INGEST_CONTRACT"
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, archived, v1_archived_ir_sha,
        roll_forward_pending, module_delete_pending
    >>

ConfirmRestoreBackup ==
    /\ ~IsArchivedActive
    /\ pending_kind = "restore_backup"
    /\ pending_ir_sha = ir_sha
    /\ approved_plan_sha' = "none"
    /\ sheet_status' = "pending"
    /\ sheet_plan_sha' = "none"
    /\ sheet_import_valid' = TRUE
    /\ verdict_status' = "NONE"
    /\ verdict_ir_sha' = "none"
    /\ verdict_actor' = "NONE"
    /\ draft_approved_ir_sha' = "none"
    /\ compiled' = FALSE
    /\ phase' = DerivedPhase(has_contract, has_evidence_plan, plan_sha, "none", ir_sha, "NONE", "none", "NONE", "none", FALSE, IsArchivedActive)
    /\ ClearPendingTx
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha, ir_sha,
        archived, v1_ir_sha, v1_archived_ir_sha,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

ReviewerRecordVerdict(outcome) ==
    /\ ~IsArchivedActive
    /\ ir_sha # "none"
    /\ approved_plan_sha = plan_sha
    /\ outcome \in {"PASS", "REVISE"}
    /\ verdict_status' = outcome
    /\ verdict_ir_sha' = ir_sha
    /\ verdict_actor' = "reviewer"
    /\ draft_approved_ir_sha' = IF outcome = "REVISE" THEN "none" ELSE draft_approved_ir_sha
    /\ compiled' = IF outcome = "REVISE" THEN FALSE ELSE compiled
    /\ phase' = DerivedPhase(has_contract, has_evidence_plan, plan_sha, approved_plan_sha, ir_sha, outcome, ir_sha, "reviewer", IF outcome = "REVISE" THEN "none" ELSE draft_approved_ir_sha, IF outcome = "REVISE" THEN FALSE ELSE compiled, IsArchivedActive)
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, archived, v1_ir_sha, v1_archived_ir_sha, pending_kind,
        pending_plan_sha, pending_ir_sha, confirmation_mode, fallback_marker,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

CompileDeliverables ==
    /\ ~IsArchivedActive
    /\ NoPending
    /\ has_contract
    /\ has_evidence_plan
    /\ approved_plan_sha = plan_sha
    /\ ir_sha # "none"
    /\ verdict_status = "PASS"
    /\ verdict_ir_sha = ir_sha
    /\ verdict_actor = "reviewer"
    /\ draft_approved_ir_sha = ir_sha
    /\ ~compiled
    /\ compiled' = TRUE
    /\ phase' = "COMPLETE"
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, archived, v1_ir_sha, v1_archived_ir_sha,
        pending_kind, pending_plan_sha, pending_ir_sha, confirmation_mode,
        fallback_marker, roll_forward_pending, module_delete_pending,
        backup_exists
    >>

ArchiveV1 ==
    /\ active_ver = 1
    /\ ~archived
    /\ compiled
    /\ NoPending
    /\ archived' = TRUE
    /\ v1_archived_ir_sha' = v1_ir_sha
    /\ phase' = "COMPLETE"
    /\ UNCHANGED <<
        active_ver, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, v1_ir_sha, pending_kind,
        pending_plan_sha, pending_ir_sha, confirmation_mode, fallback_marker,
        roll_forward_pending, module_delete_pending, backup_exists
    >>

StageRollForward(mode) ==
    /\ IsArchivedActive
    /\ NoPending
    /\ mode \in {"elicitation", "chat_fallback"}
    /\ roll_forward_pending' = TRUE
    /\ pending_ir_sha' = v1_ir_sha
    /\ confirmation_mode' = mode
    /\ fallback_marker' = (mode = "chat_fallback")
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        pending_kind, pending_plan_sha, module_delete_pending, backup_exists
    >>

ResolveRollForward(decision) ==
    /\ roll_forward_pending
    /\ decision \in {"confirm", "discard"}
    /\ roll_forward_pending' = FALSE
    /\ confirmation_mode' = "NONE"
    /\ fallback_marker' = FALSE
    /\ pending_ir_sha' = "none"
    /\ IF decision = "confirm"
       THEN /\ active_ver' = 2
            /\ approved_plan_sha' = "none"
            /\ sheet_status' = "pending"
            /\ sheet_plan_sha' = "none"
            /\ sheet_import_valid' = TRUE
            /\ ir_sha' = "none"
            /\ verdict_status' = "NONE"
            /\ verdict_ir_sha' = "none"
            /\ verdict_actor' = "NONE"
            /\ draft_approved_ir_sha' = "none"
            /\ compiled' = FALSE
            /\ backup_exists' = FALSE
            /\ phase' = "EVIDENCE_GRAPH"
       ELSE UNCHANGED <<
                active_ver, phase, approved_plan_sha, sheet_status,
                sheet_plan_sha, sheet_import_valid, ir_sha, verdict_status,
                verdict_ir_sha, verdict_actor, draft_approved_ir_sha,
                compiled, backup_exists
            >>
    /\ UNCHANGED <<
        has_contract, has_evidence_plan, plan_sha, archived,
        v1_ir_sha, v1_archived_ir_sha, pending_kind, pending_plan_sha,
        module_delete_pending
    >>

StageModuleDelete(mode) ==
    /\ IsArchivedActive
    /\ NoPending
    /\ mode \in {"elicitation", "chat_fallback"}
    /\ module_delete_pending' = TRUE
    /\ pending_ir_sha' = v1_ir_sha
    /\ confirmation_mode' = mode
    /\ fallback_marker' = (mode = "chat_fallback")
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        pending_kind, pending_plan_sha, roll_forward_pending, backup_exists
    >>

ResolveModuleDelete ==
    /\ module_delete_pending
    /\ module_delete_pending' = FALSE
    /\ confirmation_mode' = "NONE"
    /\ fallback_marker' = FALSE
    /\ pending_ir_sha' = "none"
    /\ UNCHANGED <<
        active_ver, phase, has_contract, has_evidence_plan, plan_sha,
        approved_plan_sha, sheet_status, sheet_plan_sha, sheet_import_valid,
        ir_sha, verdict_status, verdict_ir_sha, verdict_actor,
        draft_approved_ir_sha, compiled, archived, v1_ir_sha, v1_archived_ir_sha,
        pending_kind, pending_plan_sha, roll_forward_pending, backup_exists
    >>

Next ==
    \/ IngestContract
    \/ SaveEvidencePlan
    \/ UpdatePlanHash
    \/ \E k \in PendingKinds, m \in {"elicitation", "chat_fallback"} : StagePending(k, m)
    \/ RestageWithElicitation
    \/ DiscardPending
    \/ ConfirmApprovePlan
    \/ ConfirmWritingSheetImport
    \/ ConfirmWritingSheetSkip
    \/ ConfirmCommitSection
    \/ ConfirmApproveDraft
    \/ ConfirmDeleteProject
    \/ ConfirmRestoreBackup
    \/ \E o \in {"PASS", "REVISE"} : ReviewerRecordVerdict(o)
    \/ CompileDeliverables
    \/ ArchiveV1
    \/ \E m \in {"elicitation", "chat_fallback"} : StageRollForward(m)
    \/ \E d \in {"confirm", "discard"} : ResolveRollForward(d)
    \/ \E m \in {"elicitation", "chat_fallback"} : StageModuleDelete(m)
    \/ ResolveModuleDelete

Spec == Init /\ [][Next]_vars

TypeOK ==
    /\ active_ver \in {1, 2}
    /\ phase \in Phases
    /\ has_contract \in BOOLEAN
    /\ has_evidence_plan \in BOOLEAN
    /\ plan_sha \in PlanShas
    /\ approved_plan_sha \in PlanShas \cup {"none"}
    /\ sheet_status \in SheetStatuses
    /\ sheet_plan_sha \in PlanShas \cup {"none"}
    /\ sheet_import_valid \in BOOLEAN
    /\ ir_sha \in IrShas
    /\ verdict_status \in VerdictStatuses
    /\ verdict_ir_sha \in IrShas
    /\ verdict_actor \in VerdictActors
    /\ draft_approved_ir_sha \in IrShas
    /\ compiled \in BOOLEAN
    /\ archived \in BOOLEAN
    /\ v1_ir_sha \in IrShas
    /\ v1_archived_ir_sha \in IrShas
    /\ pending_kind \in PendingKinds \cup {"NONE"}
    /\ pending_plan_sha \in PlanShas \cup {"none"}
    /\ pending_ir_sha \in IrShas
    /\ confirmation_mode \in ConfirmModes
    /\ fallback_marker \in BOOLEAN
    /\ roll_forward_pending \in BOOLEAN
    /\ module_delete_pending \in BOOLEAN
    /\ backup_exists \in BOOLEAN

NoUnapprovedCompile ==
    compiled =>
        (has_contract
         /\ has_evidence_plan
         /\ approved_plan_sha = plan_sha
         /\ ir_sha # "none"
         /\ draft_approved_ir_sha = ir_sha
         /\ verdict_status = "PASS")

NoStaleVerdictCompile ==
    compiled =>
        (verdict_status = "PASS" /\ verdict_ir_sha = ir_sha /\ ir_sha # "none")

NoStalePlanSheetImport ==
    (sheet_status = "imported") =>
        (sheet_plan_sha # "none" /\ sheet_import_valid)

ArchivedNeverMutates ==
    archived => (v1_ir_sha = v1_archived_ir_sha)

NoOrphanedFallbackAfterResolve ==
    NoPending => ~fallback_marker

WriterNeverSealsVerdict ==
    (verdict_status # "NONE") => (verdict_actor = "reviewer")

=============================================================================
