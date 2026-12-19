# How the essay tool works — research and evidence

Essay-writer reference for one module id at a time. It sets out the research inputs, the preview-then-save rule, and the evidence rules.

## Research inputs

The research actions under `essay_research` (`search`, `download_remaining`, `check_pdfs`, `open_source`, `snowball`, `summarize`, `critical_review`, `save_evidence`, `prune_evidence`, `save_claim_graph`, `lint_claim_graph`, `approve_plan`) operate on one sequence at a time backed by `sequence.db`.

- `essay_id`: the sequence ID (for example `MOD1004AA-1`). Required so sources never cross projects.
- `query` / `question` (for `search`): `query` is required; optional `question` defaults to the saved `AssignmentContract.question` (or `query`). `topic` is used by `summarize` and `critical_review`, not `search`. The tool never invents the question.
- `locator` (for `open_source`): downloaded file path inside the essay folder, with optional `offset` and `max_chars` slicing.
- `candidate_papers` (for `download_remaining` and `check_pdfs`), `records` / `evidence` (for `save_evidence`), and `claim_graph` / `thesis_or_purpose` + `nodes` (for `save_claim_graph`).
- `summarize` and `critical_review` accept `essay_id`, optional `topic`, `step`, `previewFingerprint`, `sources`, `claims`, and (for `critical_review`) `reviews`.
- **Internal/legacy helper fields not forwarded on MCP `essay_research`:** Older underlying research helpers accept `clarify_context` (requiring all four keys — `objective`, `background`, `issues`, and `guidance` — when supplied, each set to a non-empty answer or `{"leave_open": true}`), `packs` (local subject-note names under `Essay-writer/<module>/kb1/`, matching `local_pack_index()` in `src/essay_writer/workspace/paths.py`, with `_open_named_packs` resolving pack paths under `workspace_root()`), and `exclude_section_ids`, but the live MCP adapter in `src/essay_writer/mcp/tool_research.py` does **not** forward those three arguments. Do not pass them expecting MCP `essay_research` to apply them; framing context belongs in the Phase 1 contract and Phase 2 claim graph, and local notes must be opened via allowed essay paths.

## The five-phase order

The student and the model take turns across 5 phases with 3–4 meaningful student checkpoints (**Stop 1**: plan approval; **Stop 2**: missing PDFs if needed; **Stop 3**: Micro Writing Sheet or explicit skip; **Stop 4**: final draft approval before compile). On Form Elicitation–capable hosts, Stops 1, 3, and 4 open native checkpoint popups automatically (falling back cleanly to chat confirmation if unsupported).

1. `essay_system(action="health" | "setup" | "update" | "backups" | "support_bundle" | "copy_to_documents")` — check tool readiness, workspace setup, updates, backups, scrubbed support bundles, and Documents handoff. Do not invent that the tool is up.
2. `essay_intake(action="read_brief" | "save_contract" | "voice_profile_read" | "voice_profile_save" | "voice_profile_clear" | "upload_file")` — read uploaded materials and store the assignment contract and voice profile for **one** sequence ID.
3. `essay_research(action="search" | "download_remaining" | "check_pdfs" | "open_source" | "snowball" | "summarize" | "critical_review" | "save_evidence" | "prune_evidence" | "save_claim_graph" | "lint_claim_graph" | "approve_plan")` — gather verified opened sources, inspect disagreements, and record Stop 1 plan approval.
4. `essay_draft(action="writing_sheet_create" | "writing_sheet_import" | "writing_sheet_skip" | "next_section" | "commit_section" | "confirm_action" | "discard_action" | "acknowledge_word_count" | "gates" | "trim_check")` — record Stop 3, draft one section at a time using `@S#` markers (plus optional `visuals`), and run unified gate checks and citation-safe trim checks.
5. `essay_review(action="inspect" | "record_verdict")` — run on the isolated reviewer seat (`essay-writer --reviewer`: read-only manuscript inspection, verdict-only writes) to seal a verdict to the exact draft `ir_sha256`.
6. `essay_compile(action="preview" | "approve_draft" | "compile" | "track_changes")` — record Stop 4 student approval and deterministically compile `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json` (plus `<module>-track-changes-v<N-1>-to-v<N>.docx` on Version 2+ and on-demand version comparisons via `track_changes`, alongside the chat-only AI-Use Declaration).
7. `essay_project(action="list" | "create" | "resume" | "clone" | "archive" | "unarchive" | "delete" | "export" | "import")` — manage sequences, roll-forward versions, and verified handoff archives between devices.

Actions that treat `sequence.db` as read-only are `essay_system(action="health")`, `essay_intake(action="read_brief" | "voice_profile_read")`, `essay_research(action="check_pdfs" | "open_source" | "snowball" | "lint_claim_graph")`, `essay_draft(action="gates" | "trim_check")`, `essay_compile(action="preview")`, `essay_project(action="list" | "resume")`, and `essay_review(action="inspect")`. Note that `essay_research(action="lint_claim_graph")` and `essay_review(action="inspect")` never modify `sequence.db`, though they may write `.decision-audit-cache.json` when semantic auditing is enabled.

## Enough to start is not enough to close

Framing the question is enough to **start** research. It is not enough to **close** or compile the essay without verified opened evidence.

Background framing answers (whether provided in chat during Phase 1/2 or through the underlying research helper's framing fields) are not sources and cannot be cited. Evidence is still only what was gathered: an upload for this essay id, the assignment for this essay id, or a local subject note that was read, with the excerpt in hand.

If a page, DOI, author, title, year, quotation, or journal is not in that gathered text, it stays blank. A free look-up may fill a blank bibliographic field on a source that was already gathered when the match rules pass. A look-up **miss** is an honest miss. It is not a made-up source and it is not support for a claim.

## Only gathered sources (`not-in-sources`)

Cite only a gathered source. Do not invent authors, titles, years, quotations, page numbers, DOIs, or journal names. If the source is missing, omit the citation.

`docs/samples-study.md` is a synthetic teaching note. Reference-list lines in that note were not gathered. Do not treat them as sources, and do not copy student names or numbers out of sample drafts.

Paid resolvers are refused. Free look-ups may fill blanks on a gathered source under the match rule; they may not invent a paper.

## What stays essay-specific

- One essay id per module folder, such as `Essay-writer/MOD1004AA/` and `uploads/MOD1004AA/`. Briefs and uploads do not cross ids.
- Referencing follows the essay's confirmed style: **Harvard (Cite Them Right, UK, 13th ed.)** (`docs/referencing-harvard.md`, default when the brief is silent; EndNote style name: **Harvard**), **Harvard (Australian / UNSW)** (`docs/referencing-harvard-au.md`), or **APA 7th Edition** (`docs/referencing-apa.md`). Module detail lives in the local subject notes for that id (`Essay-writer/<module>/kb1/`), not in this file.
- Output is Word `.docx` only.
- The draft is model-assisted; the student owns what they submit and must follow their school's rules.
- No chat-app integration. A bot template is not this tool.
- Programme values (Teaching partner, Awarding university, Undergraduate programme, PROG01) are an example with no student name and no student number. They are printed on the cover only when the brief asks.

## What does not transfer

Do not run a library search, a client-pack review, a standards book choice, or a client-file shelf from this tool. Do not send the essay by email. Do not treat another job's conclusion as this essay's conclusion.
