# Draft sections and independent review

After the brief, verified sources, and argument plan are saved in `sequence.db`, the student approves the plan (Stop 1), completes or skips the Micro Writing Sheet (Stop 3), drafts one section at a time, and sends the complete draft to the isolated reviewer server (`essay-writer --reviewer`). The filename `first-draft-word.md` is retained for test compatibility.

## Sub-features

- `draft-store` saves each section draft via `essay_draft(action="commit_section")` (recorded as awaiting student review).
- `draft-review` inspects `sequence.db` read-only and seals `passed=true` via `essay_review(action="record_verdict", ir_sha256=...)` on `--reviewer`.
- `draft-gates` verifies unified citation, word-band, cover, and stylometric gates before review can pass.

## How to get to it (user POV)

- Finish gathering verified sources and approve the brief and section plan (`essay_research(action="approve_plan")`).
- Complete the short Micro Writing Sheet (`writing_sheet_import`) or explicitly skip it (`writing_sheet_skip`).
- Draft each planned section via `essay_draft(action="next_section")` and `commit_section`.
- Run independent review on the separate reviewer process (`essay-writer --reviewer`).

## Driving it with verify-essay-writer

Preconditions:

- Doctor reports the installed package version on this student folder.
- The sequence `sequence.db` has a saved contract, verified opened sources, an approved claim graph, and an imported or skipped writing sheet.

- **Draft sections.** Call `essay_draft(action="next_section")` then `essay_draft(action="commit_section")` for each planned section using `@S#` markers.
- **Review.** Start a second server with `python -m essay_writer --reviewer` and the same `ESSAY_WRITER_ROOT`. Call `essay_review(action="inspect")` then `essay_review(action="record_verdict", ir_sha256=<from inspect>, passed=true)`. The writer server does not mount `essay_review`.
- **Proof.** Check that `Essay-writer/<module>/versions/<n>/sequence.db` records the passing `review_verdicts` row bound to the latest manuscript revision and that `essay_compile(action="preview")` reports `review_passed: true` and `student_approved: false`.

The helper script stops after `launch` and `check-setup`. Run the calls above directly against the MCP servers when you verify this feature, or run the pytest vNext suite for end-to-end proof.

## Gotchas

- `essay_draft(action="next_section")` refuses until Stop 1 (`approve_plan`) and Stop 3 (`writing_sheet_import` or `writing_sheet_skip`) are recorded.
- The writer server refuses `essay_review` (`reviewer-seat-required`). The writer does not review itself.
- Editing any section after review invalidates the sealed verdict so the new draft must be re-reviewed. Omitting or passing a stale `ir_sha256` on `record_verdict` refuses with `review-stale-draft`.
- Unopened or uncited sources and gate blockers prevent a `passed=true` verdict.
