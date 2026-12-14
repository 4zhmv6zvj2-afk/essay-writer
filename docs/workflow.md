# Essay workflow

Each assignment uses one module ID. A normal semester has around four essays (or more), and each sits in its own folder so nothing in `MOD1004AA` can be read as belonging to `MOD1011AA`.

- **Templates:** `docs/templates/review.md` (person review checklist) and `docs/templates/bot.md` (Essay Bot, switched on). The bot uses the same MCP entry as Grok Build, with the share config in `docs/templates/essay-bot.share.json`. There is no separate bot tool in `essay_health`.
- **Workplace:** Essay Bot is the chat front end across **Grok Bot** and **Antigravity App**. On Grok Bot, **Grok Build** handles file work on the workspace computer; on a Mac running **Antigravity App** (configured via `--attach-antigravity` in `docs/antigravity-setup.md`), the local host runs the same tools against `~/Library/Application Support/EssayWriter` and shares `~/.essay-writer/setup.json` and `~/Documents/Essay Bot`. Save targets must be named on the local computer; Documents is neither the install folder nor a label for the computer (`src/essay_writer/install/setup.py`). When a Mac handoff folder is configured, the chat names `Documents/Essay Bot/<module>/<essay id>/` (`src/essay_writer/install/first_run_mac.py`). When `Documents` is mounted without a configured handoff folder, the finished file is named `Documents/<module>-10/` (`src/essay_writer/stages/late_chain.py`).
- **Shared package:** Grok Build, Grok Bot, and Antigravity App all call the same handlers once in `essay_writer.shells`, while Essay Bot speaks the replies.

```text
Essay-writer/<module>/ assignment file, shared by every sequence
Essay-writer/<module>/versions/<n>/ confirm state, saved copy, Word output
uploads/<module>/ host-readable originals, shared by the module
```

Example module IDs are `MOD1011AA`, `MOD1008AA`, `RPT1008AA`, and `MOD1004AA`. A sequence ID combines the module code and a version number, such as `MOD1011AA-5`.

## Sequence

Before calling the writing tools, choose one opening action: start new (`essay_version_new`), continue (listing the last-saved `essay_id`, such as `MOD1011AA-5`), create a new version from an edited file (`essay_projects` with view `roll-forward` and the module, then `essay_version_new` at `last+1`), archive, unarchive, or delete (`essay_projects`). Archiving hides a module until it is named and unarchived. Once opened, writing tools take that sequence ID while uploads and the assignment brief stay on the module.

The standing chat heading for the active essay is the sequence ID alone (`heading` on the Essay Bot reply), such as `MOD1004AA-3`. It appears when the essay opens, after each stage Confirm, and whenever the active essay changes.

Deleting a module or sequence follows three gated steps:

1. Ask which module to target.
2. Ask where to delete: the essay workspace only (`where` `grokbot`), copies on the student's computer only (`where` `local`), or both (`where` `both`).
3. Preview the exact file list and remove items only after the user selects Confirm on that card. A typed yes does not remove anything.

Scope rules for `essay_project_delete`:

- `grokbot` (or omitting `where`) removes versions, uploads, the assignment, and local subject notes in the essay workspace while leaving Word and zip copies on the student's computer. Return `leave_behind_notice` and show `computer_list` (empty when workspace-only).
- Whole-module `where` `local` requires `localPaths` listing the full path of each Word file or zip the student names. Single-sequence `where` `local` is refused.
- `where` `both` (for one sequence or a whole module) uses stored Word/zip paths and default Mac handoff names when those files exist on disk, asking for a path only when none are found. Paths not visible to the server, including on an unmounted Mac folder, stay intact and are noted in the preview. The tool never scans the computer or lists `Documents`.

Core sequence tools:

1. `essay_health`: reports server status, available tools, and drafts on disk (pointing to the latest sequence when one exists). `version` names the installed release, and `essay-writer --check-update` compares it against the newest GitHub release.
2. `essay_files`: lists or reads the module's uploads and assignment files.
3. `essay_research_summary` or `essay_research_full`: preview first, then save with identical arguments. Full research also requires `clarify_context` and may reference at most two local packs from `essay_health` (see `docs/memo-how-it-works-note.md` for input structure and why clarify answers are not evidence).
4. `essay_draft_validate`: preview then save for a draft. Saving writes a snapshot under `Essay-writer/<module>/backups/<essay_id>/` (matching stage-save snapshots). `essay_draft_restore` restores one snapshot; missing or damaged snapshots are refused, and review text is copied only from that snapshot.
5. `essay_draft_render_word`: preview writes nothing; save writes `.docx` only after validation for that exact draft has been saved.
6. `essay_revise`: applies feedback on the same essay without generating a new Word file.
7. `essay_copy_save` / `essay_copy_open`: stores or retrieves a named local copy on that essay ID after a Word save.
8. `essay_handoff`: confirm-gated `export` and `import` of a portable, manifest-verified zip bundle to move an essay sequence between Grok Bot and Antigravity App without overwriting existing versions or differing shared module files.
9. `essay_voice_profile`: reads (`action="read"`, read-only) or updates with Confirm two-step (`action="save"` or `action="clear"`, `step="preview"` then `step="save"` with `previewFingerprint`) the per-student voice profile at `<app_root>/voice-profile.json`, built from a preset (such as `Plain & Direct (ESL-friendly)`) or scrubbed past-essay samples.
10. `essay_writing_sheet`: confirm-gated (`step="preview"` then `step="save"` with `previewFingerprint`) `create` writes a 1-page Microsoft Word `writing-sheet.docx` (mirrored to the configured Mac deliverable folder when available and delivered in chat) for typing or Microsoft Word Dictate; confirm-gated `import` extracts the completed sheet into `Essay-writer/<module>/versions/<n>/student-outline/writing-sheet-draft.md`.

## Confirm

Every mutating step requires `step` (`preview` or `save`); omitting `step` is refused. A save whose arguments differ from the waiting preview, or where a gathered file or earlier save changed after preview, is refused until a fresh preview runs.

### File-work status updates

When Grok Build or any other file-work path runs across stage 1 to 10 (not only research):

- Say one short start line when the reply reports a started job, using the status sentences from the reply in that same turn (do not wait for another prompt, and do not treat a log notification as a chat line).
- Post a mid-status line only when the path signals a phase from the status sheet (`docs/templates/mid-status.md`), and do not invent a phase.
- If a long job stays silent for roughly 90 seconds, post one calm update that work is still running and wait for a phase signal or completion; do not repeat it on a fixed clock, and skip it for short jobs or when no file-work path is running.
- When work stops early or exits with an error, post the short exit line from the status sheet instead of going quiet.
- When a tip names a grading standard, reuse the opening already printed for the assignment (for a diary with a table, use "How to score high" and the printed top column; for an essay or report with a scheme, use what the mark scheme scores; otherwise use the assignment and the prompt). Never invent a band. Do not rename a diary column to "mark scheme".
- Name the Confirm card only when that stage's card is present in the latest tool result and the artifact is ready to lock. Do not add watch links or warn about a later stage's card while work is still running. A status line never saves a stage or replaces the Confirm card.

### Card and stage integrity

One Confirm saves one stage. Selecting Confirm for Stage N (with the `cardAction` and `previewFingerprint` from that stage's waiting preview) saves only that stage and leaves later stages unsaved until their own Confirm.

- Before showing a card, check the progress record; if the stage is already saved or the active stage is later, do not show that card.
- Essay Bot may only show the Confirm card the tool returned and does not pick the next stage itself.
- Post a Confirm only when its previewFingerprint matches the tool's latest result for the current open sequence. Refuse a closed draft, a wrong sequence, and inventing the next stage.
- When a sequence opens, post only the Confirm card in that tool result. That card's sequence id is the sequence that opened. Do not post a Confirm from another sequence.
- Stage 7 always asks specific questions grounded in the current draft (never generic boilerplate), accepting optional host-supplied tailored `questions`. Answering "all fine", "no changes", "none", or "skip" (such as "skip it" or "skip the questions") keeps the existing draft unchanged, opens the Confirm card, and keeps the tracking note on `Status: preview` until that card is pressed; a finished answer is one tool call spoken in the same turn.

## Word

Output is `.docx` only. Preview writes nothing; save writes the file only after validation of that same draft is saved.

Uploading a changed Word file leaves the parent sequence intact and rolls forward onto a new sequence instead of overwriting the earlier draft. An unchanged Word file stays in `loose/` with nothing written. A Word file with no saved research trail lands at user feedback, treating the first draft as complete and starting research only if the student asks.

The Word draft preview and the `.docx` output share identical content: cover lines, section headings, body text, figure and table source lines, and the reference list.

Layout and cover rules:

- Print a programme row on the cover only when the brief requests it, and print the module or sequence ID and word count when those fields are present.
- Use a real stored title as the first visible line; omit placeholder titles and never turn the question into a title.
- Body text is Arial 12, 1.5 line spacing, justified, with Heading 1 for top-level sections and a page number placed where the assignment record says (for example, lower right when the brief specifies lower or bottom right).
- Omit the student's name unless the assignment record requires it. When a registration number is required, ask once, store it on the sequence, and print it; Do not invent a registration number, and an empty required number is refused.
- All Word outputs (stages 6, 7, 9, and the stage 10 final) share this cover and footer. The draft is model-assisted; students own what they submit and must follow their institution's rules.

Word count follows the assignment documents and requirements record for that essay ID, including the target band and whether in-text Harvard citations count. When those documents state a band without a citation-count rule, a boolean `exclude_in_text_citations` flag on draft `word_rules` may apply; when neither document states a band, default bounds and `word_rules` apply while still respecting any boolean flag on the record. Counts outside the band block Word generation until the host sets `word_count_acknowledged` on the draft after the student accepts the stated length; the tool never sets that flag itself.

A Word file that was opened in Google Docs and downloaded again keeps the visible citation and drops the hidden id. That citation is listed and is not guessed.

Referencing rules are in `docs/referencing-harvard.md`.

## Research packs (annotated bibliography and critical review)

Confirming the annotated bibliography delivers `annotation.docx` (Harvard reference line followed by a few full sentences suitable for reading aloud), `download-list.docx`, and `papers.zip`:

- `download-list.docx` contains **leftovers only**: sources that fit the assignment question and plan and are not already in `papers.zip`, never duplicating `annotation.docx` or saved PDFs. Unmatched sources stay off the list. The confirm reply also includes a links card with titles and URLs for those leftovers.
- `papers.zip` holds real PDFs only.
- When offering the transition to critical review, always include **option C: Download leftovers first**. The library guide helps after the student fetches those files; file work does not fetch them on the student's behalf.

Checking local PDFs before saving:

- Compare the download list against PDF files on disk and in `Documents`, not just inside `papers.zip`.
- Inspect only paths named on the download list, in the annotation, or in known project files (`Essay-writer/<module>/`, `uploads/<module>/`, the code checkout, and local subject notes for this module). Never scan the home folder, all of `Documents`, or entire volumes, and never invent a student folder path. The code checkout is not a student save.
- When a listed source now has a PDF, refresh `annotation.docx` and `papers.zip`, report the comparison, and ask to save. Read the citation year from the PDF page title or header rather than the file's modified time. Abstract-only sources stay on the download list until a real PDF is opened.
- PDFs larger than 20 MB are read in parts on the local machine so each part remains readable, with unreadable parts noted for the later citation pass. PDF bytes stay local.

Critical review confirmation writes one Word file per paper in `critical-reviews.zip`. Each critical-review note is opened from disk, and student-facing notes never name a model (`does not name a model`). Any Word file or zip copied to `Documents` has macOS quarantine and provenance attributes cleared before handoff when present.

If essay-writer MCP tools are unavailable, stop rather than hand-writing `annotation.docx`, `download-list.docx`, or `papers.zip`. Student chat never shows `~/...` or unrequested drive paths; mention `Documents/...` only when that folder exists on the computer, otherwise keep deliverables in chat and on the active sequence.

Grok Build writes these files (the draft writer produces none of them). Every quotation in an annotation or paper note must be an exact span of the gathered text, and internal step names are never written into those files.

## Photos

A PNG, JPEG, GIF, or WEBP image in `loose/` is read in the app so the preview shows the extracted words. Saving files the photo and text under `uploads/<module>/` for every sequence so `essay_files` can read them. Empty or damaged photos are refused without filing anything.

Grok Build handles this via `essay_writer.brief.vision.prepare_photo`.

## Research search, gates, and the reviewer

`essay_search` runs preview then save, writing `search-results.json` and `search-results.md` on the sequence. Grok Build invokes `essay_writer.research.search.essay_dig`.

- **Providers and flags:** A Consensus key turns Consensus on for the search. No key leaves Consensus off and the search stays on OpenAlex. `ESSAY_WRITER_CONSENSUS=0` disables Consensus and `ESSAY_WRITER_CONSENSUS=1` enables it when a key is stored (`essay_health` reports the active setting). OpenAlex runs without a key on a small IP-shared daily budget; `OPENALEX_API_KEY` raises that budget. Unpaywall runs only when an email is stored.
- **Honest status reporting (`not-in-sources`):** A paper appears on the results card only if a lookup actually returned it. Refused lookups (due to keys, plan limits, budgets, or network errors) record their status and reason on the card and in `lookup_note` instead of reporting "no papers found".
- **Key collection:** Ordinary setup collects the Consensus key and plan, Unpaywall email, and OpenAlex key on one `essay_setup` secret card without asking an ordinary user to edit a `.env` file. Direct environment variables (`CONSENSUS_API_KEY`, `ESSAY_WRITER_UNPAYWALL_EMAIL`, `ESSAY_WRITER_CONSENSUS_PAID`, `OPENALEX_API_KEY`) are for specialist local development only.

Provider rules and links:

- **Consensus:** Searches academic papers (`https://help.consensus.app/en/articles/16516328-the-consensus-api`). Keys are created under Profile -> API & MCP Dashboard -> Keys and Clients -> New key (`https://docs.consensus.app/api-plans-and-access`, dashboard `https://consensus.app/api-mcp`). Free plans store `ESSAY_WRITER_CONSENSUS_PAID=0` (30 included calls/month, max 30, 20 papers/request, 1 req/s); Pro, Teams, Deep, and Enterprise store `1` (Pro: 500 included calls/month, max 1,000 with additional usage, 300 papers/request, pagination and full-text excerpts, 1 req/s).
- **Unpaywall:** Used for free-PDF lookup only via `?email=YOUR_EMAIL` against `https://api.unpaywall.org/v2/{doi}?email=` and OpenAlex `best_oa_location` (`https://api.openalex.org/works`), with a published 100,000 calls/day limit (`https://unpaywall.org/products/api`). `GET /v2/search` on Unpaywall retired on 18 September 2026 and returns 410. Unpaywall emails do not affect OpenAlex limits, because OpenAlex retired its polite pool in February 2026 and ignores `mailto` (`https://help.openalex.org/api/deprecations/`). Never invent an email address, and note that Unpaywall's privacy policy does not promise they will never email.
- **OpenAlex & skipped keys:** Skipping the Consensus key, Unpaywall email, or OpenAlex key requires a warning confirmation: Consensus and Unpaywall lookup stay disabled when skipped, while OpenAlex continues on the shared daily budget. A free OpenAlex key is created under Settings -> API key at `https://help.openalex.org/api/authentication/` (`https://help.openalex.org/access/pricing/`).

Gates and independent review:

- `essay_gates` is read-only. It runs mechanical gates 1–11 and blocks unquoted exact sentences copied from gathered files, without recording a review.
- Independent reviews run on a separate server (`essay-writer --reviewer`, exposing `essay_review`), which the writer server omits so the writer cannot mark its own essay passed.
- **Stage 6 review:** Runs before the first Word file and checks only whether the draft answers the assignment question. It does not check formatting or citations (the writer owns those), does not rewrite the draft or fill gaps, and does not mark top-band mark-scheme rows.
- **Stage 9 review:** Checks the same requirement list against the opened working Word file after citations are in place (assignment requirements alone are not that check). When a mark scheme table has a row for argument, evidence, or critical thinking, Stage 9 marks that row at the top band and leaves format and citation rows unchecked. A pass recorded without a file to hand in, or against an older file, does not clear Stage 9.
- Pass `stage="6"` on `essay_draft_render_word` for the first Word file or `stage="7"` after feedback edits; stage 9 does not write a Word file.
- Findings notes may flag leftover chatbot phrasing, overconfident claims, or a real opened paper stretched beyond what it found without failing the review or blocking the Word file. Invented sources still fail the source check.

## Brief-fit notes

`essay_draft_validate` and `essay_draft_render_word` return advisory `notes` alongside `blockers`. When a brief specifies section weights, a supply chain or case, or a specialist source class, `notes` flag missed items (`mark-fit-section`, `mark-fit-heading`, `mark-fit-chain`, `mark-fit-case`, `mark-fit-source`). Notes never block a save, and no criterion, weight, or band is ever invented.

## Body cites, short cites, and a student outline

Body citations land only when the gathered text supports the student's sentence (matching the idea, not just the broad topic). Unrequested papers require asking before insertion, and any rejected citation stays excluded across snapshot restores, draft overwrites, and later Word saves via `Essay-writer/<module>/versions/<n>/cite-fit.json` (which records rejected family names). When a swap does not fit, the reply explains the gap and asks what should replace it rather than restoring rejected sources.

A student can ask for citations to be shortened to roughly one or two sentences:

A stage save keeps the student's sentences, does not shorten a cited stretch, and does not store a shorten limit.

A revision of a proposed draft still shortens a cited stretch when the student asks, keeps that limit at `Essay-writer/<module>/versions/<n>/short-cites.json`, cuts a sentence only when every paper it cites is still cited in the sentences that stay, leaves quoted text uncut, and the reply says how many stretches were cut.

When the student places an outline or base prose under `Essay-writer/<module>/versions/<n>/student-outline/` (including `student-outline/writing-sheet-draft.md` imported from `essay_writing_sheet`) or at `student-outline.md` on the sequence, that outline drives the structure for stages 3 to 8:

Its headings keep the student's order, and a section the outline does not name is reported rather than dropped.

The Word file keeps the submitted sentences: it does not shorten a cited stretch, does not lift a section from the brief, and does not stretch the body, including when the student supplied no outline.

## Stage 9 review and final Word file

Stage 9 reviews the already opened working Word file and does not write a Word file. Word saves accept stage 6 for the first Word file and stage 7 after the questions and edits; `essay_draft_render_word` refuses stage 9 and does not run the specialist source-class look-up. Finish does not run that look-up either. The finished Word file is the stage 10 file.

## Stage LLM

Each Academic skills stage and the reviewer has a model, a reasoning effort, fast off, a context window, and the stage prompt we already use.

| Stage | Model | Reasoning | Fast | Context |
| --- | --- | --- | --- | --- |
| 1 | grok-4.7 | medium | off | 256000 |
| 2 | grok-4.7 | medium | off | 256000 |
| 3 | grok-4.7 | medium | off | 256000 |
| annotated-bibliography | grok-4.7 | medium | off | 256000 |
| critical-review | grok-4.7 | high | off | 256000 |
| 5 | grok-4.7 | high | off | 256000 |
| 6 | grok-4.7 | medium | off | 256000 |
| 7 | grok-4.7 | medium | off | 256000 |
| 8 | grok-4.7 | high | off | 256000 |
| 9 | grok-4.7 | medium | off | 256000 |
| 10 | grok-4.7 | medium | off | 256000 |
| eqr | grok-4.7 | xhigh | off | 256000 |

Fast is off on every stage. Context is 256000 on every stage, including critical review, the first draft, and the independent review.

Grok Build loads this table from `essay_writer.stages.stage_llm.stage_settings` through `essay_writer.stages.stage_launch.stage_launch` (`grok --model` and `--effort`).

## Stage rules and tracking

Each stage's guidance is applied as rules loaded from `essay_writer.stages.stage_llm.stage_settings` (`rules`), which Grok Build `stage_launch` passes via `grok --rules`. Those rules include the internal stage checklist walk, and for stages 2, 3, annotated bibliography, critical review, and 5 they also include the post-research plan revisit. When a voice profile is saved at `<app_root>/voice-profile.json`, `essay_stage` appends the runtime Voice Ceiling block to stage `rules` (and attaches compact `voice_profile` metadata) across stages 5 to 8.

`essay_stage` writes the tracking note at `Essay-writer/<module>/versions/<n>/tracking/<stage>.md`. Preview keeps the stage in place; Save stores the final look in that file and advances `tracking/stage.json` to the next stage. look is the student's own sentence for this stage; omit it and no final look is written. Stage 10 does not submit. A rolled-forward sequence restarts at stage 1 while keeping research and saved papers, parking the previous final under `reference/`.

## First draft and Stage 8 editing

Before Stage 5 drafting (when no student outline already locks the prose), the student chooses between creating a 1-page Microsoft Word writing sheet (`essay_writing_sheet` `create` for typing or Microsoft Word Dictate, then `import` into `student-outline/writing-sheet-draft.md`) or writing a voice-matched first draft that respects any saved Voice Ceiling.

Stage 5 authors the first draft from the critical-review markdown files (one per paper), omitting `critical_reviews` when Stage 4b notes are already saved on disk. Source papers are reopened only with `reopen` when a review markdown does not cover a needed detail, and every quotation must be an exact span of the markdown or reopened passage. Both `not-in-sources` and Confirm rules stay in force (`essay_stage` Stage 5 saves on preview and starts Stage 6 with no Confirm card, while `essay_draft_validate` and `essay_draft_render_word` keep preview-then-Confirm).

Stage 5 chat stays quiet during drafting:

- Keep each specific finding, omit unstated importance claims, and name the source.
- Do not rewrite the draft before the student sees it. Storing the final look opens stage 6 and marks the first draft ready.
- Once the independent reviewer records a `PASS` against that intact saved draft, the first-draft Word file is written with a short read-through list for the student's own edits (with no Confirm card between them).
- Keep Word preview and revision steps quiet unless the draft is blocked.
- If the critical-review markdowns exceed the stage 5 context window, trim only the repeated model line first, then split into whole-paper groups, then reopen exact passages. Never silently truncate a note, keep revising while a clear path exists, and notify the student only when those paths are exhausted.

At Stage 8 (editing and redrafting), the runtime Voice Ceiling remains active and editing follows preserve-voice minimal editing: make targeted fixes only for genuine grammar or clarity slips, citations, unsupported claims, and word-band fit without upgrading vocabulary or rewriting readable student sentences.

## vNext 5-phase workflow (default launch)

Bare `essay-writer` and `essay-writer --reviewer` now launch the 7-tool layered MCP surface by default everywhere (`--vnext` and `--vnext --reviewer` remain accepted compatibility aliases), targeting dual-era MCP `2025-11-25` and `2026-07-28` (`outputSchema` + `structuredContent` with `<6 KB` startup instructions in `src/essay_writer/prompts/vnext/instructions.md`):

- **6 writer doors (`essay-writer`):** `essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, and `essay_system`.
- **1 isolated read-only reviewer door (`essay-writer --reviewer`):** `essay_review`, opening `sequence.db` read-only (`?mode=ro` + `PRAGMA query_only = ON`) before sealing a `ReviewVerdict` to the inspected `ManuscriptIR` SHA-256.
- **5 deterministic phases:** `INGEST_CONTRACT` (brief, mark scheme, and voice baseline) → `EVIDENCE_GRAPH` (verified opened sources and non-templated `ClaimGraph`) → `MICRO_SHEET_AND_DRAFTING` (length-scaled Micro Writing Sheet of `2`/`3`/`4`/`5–6` rough points as live Voice Anchor plus fresh 1-section context slices) → `VERIFY_AND_REVISE` (unified 4-group gate pipeline and independent review) → `COMPILE` (zero-LLM deterministic compilation of `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json`).
- **Single-database cutover & cloud-sync-safe persistence:** New vNext essays write exclusively to one `sequence.db` file (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, zero lingering `-wal`/`-shm` sidecars) plus ordinary visible essay folder files (briefs, PDFs, `writing-sheet.docx`, compiled Word outputs), never creating legacy `state.json`, `draft.json`, `sources.json`, `tracking/stage.json`, or `.drafts/`. Time-unlimited `pending_tx` previews let multi-day breaks or sudden shutdowns resume cleanly in a fresh chat via `essay_project(action="resume")`. Pre-update older-format folders without `sequence.db` appear in `essay_project(action="list")` as **Previous version (read-only)** and are never mutated (`legacy-format-readonly`): students can finish editing those Word drafts in Word or start a fresh essay in the new format using the same brief and PDFs.
- **Zero-terminal maintenance (`essay_system`):** Students run health checks, setup, updates (with a plain-English pre-update notice advising students to finish in-progress older-format essays first), native SHA-256-verified `sequence.db` backups (`create`/`list`/`restore` with `pending_tx` confirmation), Documents copies, and mode-`0600` privacy-scrubbed support zips (including a redacted `sequence-snapshot.json`) directly from chat.

## Out of this tool

Slack, a friend-bot template, paid resolvers, and PDF as the output.

Free look-ups (Crossref, OpenAlex, doi.org, Unpaywall) may fill blank `doi`, `container`, `volume`, `issue`, `pages`, `publisher`, `place`, `url`, or `accessed` fields on a source already gathered for this essay ID when the gathered text contains the title or DOI and the record matches. Author, year, and quotations always come from the file only; misses stay blank and are logged in `resolvers_called`. Confirm stores the research pack for later steps.
