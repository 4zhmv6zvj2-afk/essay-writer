# Final compiled Word

The finished essay is `<module>-final.docx`, compiled deterministically by Phase 5 (`essay_compile(action="compile")`) only after the isolated reviewer seals a passing verdict (`ir_sha256`-bound) AND the student explicitly approves the reviewed draft (Stop 4). Compilation does not submit the essay. The filename `stage-10-word.md` is retained for test compatibility.

## Sub-features

- `final-review` records a passing verdict via `essay_review(action="record_verdict", ir_sha256=..., passed=true)` bound to the current draft revision.
- `final-approve` records explicit Stop 4 student approval via `essay_compile(action="approve_draft")`.
- `final-compile` writes `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, `<module>-provenance.json`, and (on Version 2+) `<module>-track-changes-v<N-1>-to-v<N>.docx` and leaves submission to the student.

## How to get to it (user POV)

- Finish drafting and pass independent review on the current draft.
- Read the reviewed draft and approve it for Word export (Stop 4 popup or chat confirmation).
- Compile the final Word deliverables and review the output files.
- Submit the file yourself. The tool does not submit.

## Driving it with verify-essay-writer

Preconditions:

- Doctor reports the installed package version on this student folder.
- All planned sections are saved in `sequence.db`, unified gates pass, and independent review has sealed a passing verdict for the latest manuscript revision.

- **Approve the reviewed draft.** On the writer server, call `essay_compile(action="approve_draft")` (resolving the native Form Elicitation popup or `essay_draft(action="confirm_action", tx_id=...)` if staged).
- **Compile deliverables.** Call `essay_compile(action="compile", copy_to_documents=true)` (omit `copy_to_documents` or pass `false` to keep files strictly in the workspace folder). Compilation writes `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json` (plus `<module>-track-changes-v<N-1>-to-v<N>.docx` on Version 2+) inside `Essay-writer/<module>/versions/<n>/` and does not submit. Use `essay_compile(action="track_changes", from_version=..., to_version=...)` to compare any two saved versions on demand.
- **Proof.** Verify all four core artifacts exist (and the Track Changes comparison `.docx` on Version 2+), `<module>-provenance.json` carries `docx_sha256` matching `<module>-final.docx` and `student_approved_ir_sha256`, and compiling without Stop 4 approval refuses with `student-approval-required`.

The helper script stops after `launch` and `check-setup`. Run the calls above directly against the MCP servers when you verify this feature, or run the pytest vNext end-to-end suite for full proof.

## Gotchas

- Editing even one word after review or Stop 4 approval invalidates both seals until re-reviewed and re-approved.
- The writer server has no `essay_review` tool. Looking for it there and compiling anyway fails this feature.
- Compiled files live in `Essay-writer/<module>/versions/<n>/`; copy to Documents either directly with `copy_to_documents=true` on compile or afterwards via `essay_system(action="copy_to_documents")`.
- Compilation never submits the essay to any external system.
