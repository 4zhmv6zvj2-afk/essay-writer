# Refusals

A student is stopped only when continuing would be wrong, misleading, or lose saved state.
A recoverable defect is a fallback. The same code is the incident record.
Internal detail stays in the operator log.
The where column is a file name. The test owns the codes.

| code | student copy | disposition | next step | where |
| --- | --- | --- | --- | --- |
| preview | That step was not shown in a form this chat can save. | refuse | The reason sentence names the next step. | confirm.py |
| preview | This step has not been shown yet. Ask me to show it, then save. | refuse | The reason sentence names the next step. | confirm.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | confirm.py |
| preview | The saved files changed after that step was shown. Ask me to show it again. | refuse | The reason sentence names the next step. | confirm.py |
| repo-not-save | The code checkout is not a student save. | refuse | The reason sentence names the next step. | confirm.py |
| debug-export | (built at the tool) | refuse | The reason sentence names the next step. | debug_log.py |
| debug-export | The export could not be written. | refuse | Ask me to export the log again. | debug_log.py |
| debug-wipe | That request does not clear the run log. | refuse | Ask again with delete the logs, or clear debug log. | debug_log.py |
| debug-wipe | Say what you want cleared, such as delete the logs or clear debug log. | refuse | The reason sentence names the next step. | debug_log.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| search | Name the search query. An empty query does not invent papers. | refuse | The reason sentence names the next step. | search.py |
| search | (built at the tool) | refuse | The reason sentence names the next step. | search.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | downloads.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | files.py |
| files | action must be list, read, or page_image | refuse | Send action as list, read, or page_image. | files.py |
| files | kind must be upload, brief, or sequence | refuse | Ask for uploaded files, the assignment brief, or sequence files, then try again. | files.py |
| files | sequence read needs a numbered sequence id, such as MOD1011AA-1 | refuse | Send a numbered essay ID such as MOD1011AA-1, then try again. | files.py |
| files | read needs the file name inside this essay | refuse | The reason sentence names the next step. | files.py |
| files | brief read only opens brief.md, brief.txt, brief.docx, or brief.pdf | refuse | The reason sentence names the next step. | files.py |
| files | that file is not in this essay | refuse | The reason sentence names the next step. | files.py |
| cross-essay | (built at the tool) | refuse | Name a PDF file from this essay. | files.py |
| invented | Do not invent a student folder path. | refuse | Name a folder you chose. I will not invent one. | files.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| topic | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| preview | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| industry | Industry was not sent in a form I can read. It is not evidence. | refuse | Send industry in a form I can read, or leave it off. | research.py |
| exclude | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| clarify | (built at the tool) | refuse | The reason sentence names the next step. | research.py |
| packs | Reference sets must be a list of local reference set names. Do not invent one. | refuse | Send the local reference set names. | research.py |
| exclude | exclude_section_ids must be the section ids a person chose to leave closed. | refuse | Send the section ids you chose to leave closed. | research.py |
| host_voice | That extra field is not stored evidence. Leave it off this save. | refuse | The reason sentence names the next step. | research.py |
| packs | At most two local reference sets. Do not invent extras. | refuse | Keep at most two local reference sets. | research.py |
| packs | (built at the tool) | refuse | Choose a local reference set that already exists for this essay, then try again. | research.py |
| setup | The file-work program stays where it is already installed. This step does not install it, and it does not install it on the Mac. Set up again without asking me to install it. | refuse | The reason sentence names the next step. | setup.py |
| setup | Save both folders on the cloud computer, or both on this computer. A split between the two is refused. | refuse | The reason sentence names the next step. | setup.py |
| setup | The Unpaywall email is not usable. Skip it, or give an email address. The value is not repeated here. | refuse | The reason sentence names the next step. | setup.py |
| setup | (built at the tool) | refuse | The reason sentence names the next step. | setup.py |
| setup | Say whether the Consensus plan is Free or Pro before the key is saved. Teams, Deep, and Enterprise use the same paid flag as Pro. Nothing was written. | refuse | The reason sentence names the next step. | setup.py |
| setup | Skip is not saved until the warning is confirmed. Nothing was written. | refuse | The reason sentence names the next step. | setup.py |
| setup | This computer has no cloud workspace. Name both app_path and kb1_path to save on this computer. Documents is not used, and it is not labelled as the cloud computer. | refuse | The reason sentence names the next step. | setup.py |
| setup | Give both app_path and kb1_path, or omit both to use the cloud computer. | refuse | The reason sentence names the next step. | setup.py |
| repo-not-save | The code checkout is not a student save. | refuse | The reason sentence names the next step. | setup.py |
| setup | Could not create the folders. Allow file access, then try setup again. | refuse | Allow file access, then try setup again. | setup.py |
| state | (built at the tool) | refuse | The reason sentence names the next step. | state.py |
| stage | (built at the tool) | refuse | The reason sentence names the next step. | state.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff.py |
| handoff | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff.py |
| handoff | (built at the tool) | refuse | The reason sentence names the next step. | sequence_handoff_errors.py |
| voice-profile | (built at the tool) | refuse | The reason sentence names the next step. | voice_profile.py |
| essay-id | (built at the tool) | refuse | The reason sentence names the next step. | writing_sheet.py |
| writing-sheet | (built at the tool) | refuse | The reason sentence names the next step. | writing_sheet.py |
| smaller-questions | A missing or refused smaller-question list leaves the confirmed question. | fallback | The gather continues with the confirmed question. | search.py |
| word-title-spare | A refused Word title becomes the spare title Essay. | fallback | The Word file still uses the spare title. | docx_primitives.py |
| pdf-gap-unwritten | A gap note that cannot be saved stays in memory for this read. | fallback | The paper is still opened. The gap file is unchanged. | cite_open.py |
| pdf-gap-unwritten | A gap note that cannot be saved stays in memory for this read. | fallback | The paper is still opened. The gap file is unchanged. | pdf_gaps.py |
| state-damaged | The state file is damaged. | refuse | Ask me to show this step again. The file is not replaced. | state.py |
| state-field-filled | A missing state field is filled in memory. | fallback | The file is unchanged until the next save. | state.py |
| state-unknown-field | An unknown state field is kept. | fallback | The file is unchanged until the next save. | state.py |
| read-retry | A read is tried again after a timeout, a DNS failure, a 429, or a 5xx. | retry | The next try uses the same address. | safe_url.py |
| read-fallback | A read stopped after its tries. | fallback | Try this look-up again. | safe_url.py |
| read-dns | The host did not resolve. | fallback | Check the address and try again. | safe_url.py |
| read-redirect | The address redirected too many times. | fallback | Use a direct link. | safe_url.py |
| read-too-large | The file is larger than the cap. | fallback | Use a smaller file. | safe_url.py |
| read-bad-json | The look-up did not return JSON. | fallback | Try this look-up again. | search.py |
| page-cursor-repeat | This page repeated a cursor. | fallback | The gather stops on this page. Try the look-up again. | search.py |
| version-archived-readonly | (built at the tool) | refuse | Upload your edited Word file or start a new version to make changes. | mcp/common.py |
| invalid-roll-forward-stage | (built at the tool) | refuse | Choose Stage 4 (Verify and revise), or pick Stage 1 (brief), Stage 2 (sources and plan), or Stage 3 (drafting). | mcp/common.py |
| rubric-numeric-score-forbidden | (built at the tool) | refuse | Rewrite the examiner feedback in plain qualitative language tied to the rubric criteria without marks out of 100 or predicted grades, then record the verdict again. | mcp/common.py |
| evidence-source-in-use | (built at the tool) | refuse | Remove or replace citations to that source in your argument plan or saved draft first, then try removing the source again. | mcp/tool_research.py |
| review-stale-draft | (built at the tool) | refuse | Inspect the latest saved draft again, then record the review outcome. | mcp/tool_review.py |
| not-archived | (built at the tool) | refuse | Archive this essay first if you want to remove it. | engine/ui_delete_archived.py |
| stale-trash-state | (built at the tool) | refuse | Refresh the Companion UI and review the essay before trying again. | engine/ui_delete_archived.py |
| desktop-confirmation-unavailable | (built at the tool) | refuse | Remove the archived essay folder manually in Finder or File Explorer if you want it gone. | engine/ui_delete_archived.py |
| delete-confirmation-in-progress | (built at the tool) | refuse | Finish or cancel the open confirmation dialog first. | engine/ui_delete_archived.py |
| delete-confirmation-cooldown | (built at the tool) | refuse | Wait a few seconds, then click Move to Trash again if you still want to remove it. | engine/ui_delete_archived.py |

## vNext MCP `error_code` and `WorkflowGateError` refusals

The live 8-tool MCP surface (`server_vnext.py` and per-tool handlers under `src/essay_writer/mcp/`) returns structured `error_code` values alongside plain-English `summary` and `next_step` fields. Their canonical cross-client catalog (categories, retryability, and localized `en` / `zh-HK` / `zh-CN` student copy) lives in `contracts/refusals.json`. These entries are kept separate from the `refuse()`/`note()` table above (which `tests/test_refusals.py` audits directly against `refuse()` and incident-log calls).

- `plan-approval-required` (`WorkflowGateError` / `CompileError`, `engine/fsm.py`, `engine/ui_writing_sheet.py`, `mcp/tool_research.py`, `mcp/transactions.py`, `engine/compiler.py`) — Contract or argument plan is missing or unapproved; review and approve the assignment summary and section plan before drafting or compiling.
- `writing-sheet-required` (`WorkflowGateError`, `engine/fsm.py`) — Micro Writing Sheet decision is still pending; offer the sheet and import notes, or record an explicit skip before drafting.
- `all-sections-drafted` (`WorkflowGateError`, `engine/fsm.py`) — All planned sections are already drafted and no open revision tickets remain; run independent review on the saved draft or pass `section_id` to revise a specific section.
- `missing-sequence` (`mcp/tool_draft.py`, `mcp/tool_compile.py`) — No essay sequence exists for the requested ID; create or resume an essay project first.
- `missing-manuscript` (`engine/compiler.py`, `mcp/tool_draft.py`) — No saved draft sections exist yet; draft and save at least one section first.
- `unreviewed-manuscript` (`engine/compiler.py`) — Draft has changed or lacks a passing independent review verdict for the current `ir_sha256`; run `essay_review` on the latest draft first.
- `review-stale-draft` (`mcp/tool_review.py`, also recorded via `refuse()` above) — `record_verdict` omitted `ir_sha256` or passed a hash that no longer matches the inspected manuscript; call `essay_review(action="inspect")` again and record the verdict against the latest draft.
- `student-approval-required` (`engine/compiler.py`) — Review passed, but Stop 4 student approval has not been recorded for this draft revision; review the draft and call `essay_compile(action="approve_draft")`.
- `gate-blockers` (`engine/compiler.py`) — Required citation, source, contract, or stylometry gate blockers remain; fix the flagged items and re-run independent review.
- `rubric-numeric-score-forbidden` (`engine/reviewer.py`, `mcp/common.py`, also recorded via `diagnostics_incident.note(..., disposition="refuse")` above) — Reviewer feedback contained marks out of 100, numeric scores, or predicted grades; rewrite in qualitative rubric language and record the verdict again.
- `manual-citation-not-refused` (`engine/ui_sources_casing.py`, `mcp/tool_ui_sources.py`) — Manual citations are only permitted when live Camp Cite verification refuses the source with `UNSUPPORTED_SECTION` in the active referencing style.
- `evidence-source-in-use` (`engine/research_ops.py`, `mcp/tool_research.py`, also recorded via `diagnostics_incident.note(..., disposition="refuse")` above) — Source cannot be pruned while cited by the argument plan or saved draft; remove or replace citations first.
- `unverified-source-metadata` (`engine/add_pdf_fields.py`, `engine/research_ops.py`, `mcp/tool_research.py`) — Saved essay sources (`save_evidence` and `add_pdf`) refuse records marked `source_origin="unverified"`; verify bibliographic fields against the opened PDF or a trusted registry and omit unknown fields instead of guessing.
- `reviewer-seat-required` (`mcp/server_vnext.py`) — `essay_review` was called on the writer server; run independent review on the isolated `--reviewer` connection.
- `writer-seat-only` (`mcp/server_vnext.py`) — A writer tool was called on the reviewer server; switch back to the writer connection.
- `version-archived-readonly` (`engine/compiler.py`, `engine/add_pdf.py`, `engine/ui_access.py`, `store/sequence_db.py`, `mcp/common.py`, `mcp/transactions.py`, also recorded via `diagnostics_incident.note(..., disposition="refuse")` above) — Completed compiled version is archived read-only; upload an edited Word file or clone a new version to make changes.
- `module-archived` (`engine/add_pdf.py`, `engine/ui_access.py`, `store/sequence_db.py`, `mcp/common.py`) — Target module is manually archived; confirm reopening or unarchive it before mutating.
- `invalid-roll-forward-stage` (`mcp/common.py`, also recorded via `diagnostics_incident.note(..., disposition="refuse")` above) — Roll-forward refused Stage 5 / Compile / Complete / Archive or an unknown stage; choose Stage 4 (default) or Stages 1–3.
- `tx-stale` / `tx-missing` (`mcp/transactions.py`, `mcp/common.py`) — Staged pending preview (`pending_tx` or workspace pending previews such as `.pending-module-delete` / `.pending-rollforward`) is missing or invalidated because underlying data changed; generate a fresh preview before confirming.
- `elicitation-required` (`mcp/tool_draft.py`, `mcp/common.py`) — Host declares Form Elicitation support, so `confirm_action` refused a staged transaction that has not legitimately entered `chat_fallback`; confirm or cancel in the native popup instead.
- `delete-preview-failed` (`mcp/tool_project.py`) — Delete preview failed; check the module name and delete scope, then preview again.
- `invalid-input` / `invalid-mode` / `invalid-version` / `missing-version` / `same-version` / `invalid-output-dir` / `symlink-refused` / `repo-write-refused` / `not-found` / `unknown-action` / `unknown-tool` (`mcp/server_vnext.py`, `mcp/common.py`, per-tool handlers, `engine/compiler.py`) — Argument, path, target-version, or tool/action validation failures; follow the returned `next_step` message.
- `word-render-failed` / `storage-error` / `io-error` (`engine/compiler.py`, `mcp/common.py`) — Deliverable generation or storage/I/O errors; check file locks/permissions, retry, or pack a privacy-scrubbed support bundle via `essay_system(action="support_bundle")`.
- `camp-cite-cli-unavailable` (`mcp/camp_cite_autofetch.py`, `mcp/camp_cite_errors.py`, `mcp/common.py`) — Verified `camp-cite-cli` citation binary could not be located, auto-downloaded, verified, or executed (offline download failure, unsupported platform such as Intel Mac or ARM Linux, `CAMP_CITE_NO_AUTO_DOWNLOAD=1`, or missing/tampered/symlinked `CAMP_CITE_CLI_PATH`); follow the returned `next_step` recovery instructions.
- `archive-failed` / `unarchive-failed` / `archive` / `unarchive` / `essay-id` / `repo-not-save` / `voice-profile` / `check-refused` / `convert-refused` / `compile-error` / `unexpected-error` (`mcp/tool_project.py`, `mcp/intake_voice.py`, `mcp/tool_camp_cite.py`, `mcp/common.py`, `workspace/vnext_projects.py`) — Refusal and fallback error codes emitted by archive/unarchive helpers, voice-profile intake validation, `camp_cite` check/convert refusals, `CompileError`, or unhandled exceptions; follow the returned `next_step` message.
- `citation-marker-not-allowed` (`engine/ui_draft.py`, `mcp/tool_ui_draft.py`) — In-app Draft sentence edits preserve locked citations and reject raw or forged `@S#` citation markers inside edited prose; remove the marker and save again.
- `stale-draft` (`engine/ui_draft.py`, `mcp/tool_ui_draft.py`) — In-app Draft sentence edit carried an `expected_ir_sha256` hash that no longer matches the latest saved draft; refresh the **Draft** tab and reapply your edit.
- `draft-stale` (`engine/ui_draft_free_edit.py`, `mcp/tool_ui_draft.py`) — In-app free-edit section save carried an `expected_ir_sha256` hash that no longer matches the latest saved draft; refresh the **Draft** tab before saving again.
- `citation-unknown-source` / `citation-retracted-source` / `citation-rejected-source` / `citation-raw-author-year` / `citation-references-from-model` / `citation-references-heading` / `citation-broken-marker` / `citation-marker-issue` / `citation-page-unverified` / `citation-unprinted-page` / `citation-secondary-unverified` / `citation-secondary-overuse` / `citation-quote-not-in-source` / `citation-unquoted-exact` / `citation-off-topic-source` / `citation-no-evidence-overlap` / `citation-number-mismatch` / `citation-decorative` / `citation-refused-unsupported` / `citation-manual-unverified` (`engine/ui_draft_free_edit.py`, `engine/gates.py`, `citations/manual_citation_gates.py`, `mcp/tool_ui_draft.py`) — Gate 1 citation, page, quote, relevance, grounding, unsupported-source refusal, and manual-citation integrity checks enforced on free-edit section saves and gate audits; fix the flagged citation or quote issue and save again.
- `corrupt-docx` / `encrypted-docx` / `file-exists` / `file-not-found` / `file-too-large` / `invalid-file` / `legacy-doc` / `same-file-overwrite` / `unsafe-xml` / `zip-bounds-exceeded` (`camp_cite/_docx_zip_guard.py`, `camp_cite/_docx_security.py`, `camp_cite/docx_io.py`, `mcp/tool_camp_cite.py`) — Standalone Camp Cite `.docx` safety, archive-bound, XML-safety, and overwrite refusals; save a clean `.docx` copy or pick a new output filename and try again.
- `ambiguous-source-style` / `citation-manager-fields-refused` / `comments-refused` / `empty-input` / `footnotes-endnotes-refused` / `missing-or-unparseable-references` / `mixed-source-style` / `same-source-and-target-style` / `text-boxes-refused` / `tracked-changes-refused` / `unsupported-style` (`camp_cite/engine.py`, `camp_cite/_engine_convert_detect.py`, `mcp/tool_camp_cite.py`) — Standalone Camp Cite referencing style conversion refusals emitted when a document cannot be safely parsed or converted automatically; follow the returned `next_step` message.
- `not-archived` (`engine/ui_delete_archived.py`, `mcp/tool_ui_delete_archived.py`, also recorded via `note()` above) — Human-only Trash refused an active (non-archived) essay; archive the essay first if you want to remove it.
- `stale-trash-state` (`engine/ui_delete_archived.py`, `mcp/tool_ui_delete_archived.py`, also recorded via `note()` above) — `expected_state_sha256` or on-disk essay state changed before or during the native confirmation dialog; refresh the Companion UI and try again.
- `desktop-confirmation-unavailable` (`engine/ui_delete_archived.py`, `mcp/tool_ui_delete_archived.py`, also recorded via `note()` above) — Native OS confirmation dialog is unavailable, headless, timed out, or restricted by device policy; remove the archived folder manually in Finder or File Explorer.
- `delete-confirmation-in-progress` (`engine/ui_delete_archived.py`, `mcp/tool_ui_delete_archived.py`, also recorded via `note()` above) — Another archived-essay confirmation dialog is already open; finish or cancel it first.
- `delete-confirmation-cooldown` (`engine/ui_delete_archived.py`, `mcp/tool_ui_delete_archived.py`, also recorded via `note()` above) — Short cooldown after a canceled or timed-out confirmation dialog; wait a few seconds and try again.
