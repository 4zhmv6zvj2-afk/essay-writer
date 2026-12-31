# Essay Writer

A confirm-gated academic writing workflow that guides a student through research, drafting, independent review, and Word export while enforcing source grounding and UK Harvard (Cite Them Right, 13th ed.), Australian Harvard (UNSW), or APA 7th Edition referencing.

## Language

**Sequence**:
A numbered essay, report, or reflective diary workspace tied to a module code (for example `MOD1011AA-1`) and persisted in one `sequence.db` file across all five workflow phases.
_Avoid_: Session, job, project

**Phase**:
One of the five active deterministic states in a sequence (`INGEST_CONTRACT`, `EVIDENCE_GRAPH`, `MICRO_SHEET_AND_DRAFTING`, `VERIFY_AND_REVISE`, and `COMPILE`), followed by the terminal `COMPLETE` state once compiled and auto-archived. Roll-forward UI wording uses **Stages 1–4** (Stage 1 brief, Stage 2 sources and plan, Stage 3 drafting, Stage 4 verify and revise; Stage 5/compile/complete/archive refused) to describe where a new version re-enters the five-phase workflow.
_Avoid_: Round, pass

**Brief**:
The student's assignment instructions and optional mark scheme for a module, governing format, word band, and section shape.
_Avoid_: Prompt, spec, instructions

**Opened Source**:
A gathered local PDF (or text file) inside the essay folder whose actual page text, printed page numbers, author line, and publication year have been read on disk to verify citations and record its `file_sha256`.
_Avoid_: Downloaded file, raw attachment, PDF document

**Canonical Source**:
A single distinct scholarly work identified by its stored identifier, canonical DOI, or normalized title, year, and author rather than list position or title alone.
_Avoid_: Paper record, citation row, source entry

**Gather Floor**:
The minimum number of distinct canonical sources required before writing, taken from the brief's stated count or eight works per 1,000 words when silent.
_Avoid_: Source quota, target count, search threshold

**Independent Review**:
The separate pass-or-fail verification gate run on the isolated reviewer seat that inspects the saved `ManuscriptIR`, opened sources, and 4-group gate report before sealing a verdict to `ir_sha256`.
_Avoid_: Quality check, EQR audit, peer review

**Reviewer Seat**:
The isolated MCP server (`essay-writer --reviewer`, with `--vnext --reviewer` accepted as a compatibility alias) with read-only manuscript inspection and verdict-only writes, authorized to inspect saved drafts and record an independent review verdict; the 7-tool writer server (`essay-writer`) always refuses `essay_review`.
_Avoid_: Reviewer mode, grader role, reviewer persona

**Deliverable Handoff (Mac & Windows)**:
Copying finished Word files and source archives for a sequence or standalone file into the student's deliverable folder (`Documents/Essay Bot/<module>/<essay id>/` on macOS, clearing quarantine attributes on product-generated Word outputs, or OneDrive-aware `Documents\Essay Bot\<module>\<essay id>\` on Windows) without modifying files in place.
_Avoid_: Build handoff, quarantine copy, loose transfer

**First-Run Setup**:
Installing an uploaded distribution, verifying its checksum, configuring the host MCP servers (`--attach-antigravity`, `--attach-dsh`, or `--attach-mcp`), and remembering the Mac or Windows handoff folder.
_Avoid_: Boot script, setup runner, bootstrapper

**Cover Spec**:
The structured set of title-page fields, anonymisation rules, and marking-table criteria extracted from an assignment's brief without inventing missing fields.
_Avoid_: Cover config, title metadata, front-page schema

**Download State**:
The persisted sequence record of attempted source links, saved open-access PDFs, and unresolved candidate items carried into the leftover download list.
_Avoid_: Fetch cache, link manifest, download ledger

**Search Record**:
The persisted sequence record of academic search queries, returned source metadata, gather-floor status, and lookup fields available for source verification.
_Avoid_: Search cache, query dump, results JSON

**Referencing Styles (UK Harvard, Australian Harvard, APA 7th)**:
The three author-date citation and reference-list systems supported across in-text formatting, italicised reference runs, A–Z ordering, year-letter disambiguation, and final Word compliance verification: UK Harvard (`harvard_ctr`, Cite Them Right 13th ed.), Australian Harvard (`harvard_au`, UNSW), and APA 7th Edition (`apa7`).
_Avoid_: Bibliography style, citation formatting, ref style

**Camp Cite**:
The isolated, stdlib-only multi-style referencing engine (`src/camp_cite/`) exposed as the standalone `camp_cite` MCP tool for generating, checking, and converting reference lists in UK Harvard (13th ed.), Australian Harvard (UNSW), and APA 7th Edition without opening an essay sequence.
_Avoid_: Reference plugin, bibliography script

**Decision AI / Reranker**:
Optional probability-scoring decision and reranker models (`src/decision_model/` + `src/essay_writer/decisions/`) that augment free local deterministic checks with discovery reranking, Stop 1 plan contradiction checks, two-lane text + visual claim auditing, and prompt-injection sentinels.
_Avoid_: Chat reviewer, auto-grader

**Track Changes**:
A native Microsoft Word revision-markup comparison document (`w:ins` / `w:del`) generated automatically on V2+ compilation as `<module>-track-changes-v<N-1>-to-v<N>.docx` or on demand via `essay_compile(action="track_changes")`.
_Avoid_: Plain diff, text changelog

**Tutor Comments**:
Reviewer or tutor Word comments extracted from an uploaded `.docx` during roll-forward (`word/docx_primitives.py`) and surfaced as a structured checklist while preparing the next version.
_Avoid_: Raw annotations, untracked feedback

**Citation Marker**:
A source-id placeholder (`[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or narrative `@S3`) written in drafts so deterministic Word compilation resolves exact in-text citations and reference entries from verified sources.
_Avoid_: Inline tag, citation token, short-id placeholder

**Roll-Forward**:
Creating a new numbered sequence version (`<module>-<n+1>`) at Stages 1–4 (default Stage 4 — Verify and revise; Stage 5 refused) from an existing or completed archived version—either from a student-edited or tutor-commented Word `.docx` (re-linking recognised Harvard or APA 7th citations back to `@S#` and extracting any tutor comments) or as a clean clone—while clearing old verdicts, approvals, and archive state and leaving the parent version byte-for-byte untouched.
_Avoid_: Version clone, sequence copy, carry-over

**Completed Version Archive**:
The automatic read-only freeze (`version_archived=1`) applied to a single compiled sequence version upon final Word export (`Completed (archived)`), protecting its approved deliverables while keeping the module open for new roll-forward versions.
_Avoid_: Module lock, global archive, legacy freeze

**Manuscript IR**:
The canonical, versioned intermediate representation of an essay's sections, sentence provenance, locked citation anchors, student seed notes, and revision log, sealed by a deterministic SHA-256 content hash (`ir_sha256`).
_Avoid_: Draft JSON blob, markdown state, serialized pack

**Stylometric Profile**:
A quantitative voice baseline computed from past student writing samples, imported Micro Writing Sheet notes, or a preset (measuring sentence-length distribution, clause depth, nominalization density, connector cadence, and citation integration) used to keep drafting consistent and check for register inflation.
_Avoid_: Tone prompt, writing persona, style template

**Micro Writing Sheet**:
A compact 1-page Microsoft Word sheet (`writing-sheet.docx`) or the matching interactive **Writing Sheet** tab in the Companion UI, scaled gently by target word count (`2` points up to 1,500 words, `3` points for 1,501–3,500, `4` points for 3,501–5,500, and `5–6` points above 5,500) where the student supplies rough bullets, broken sentences, or dictated notes that serve as both structural anchors and a live Voice Anchor.
_Avoid_: Full draft worksheet, essay template, rough-draft questionnaire

**Companion UI (MCP App)**:
The 4-tab side-by-side interactive interface (`ui://essay-writer/sources.html`, **Progress & Review**, **Citations & Sources**, **Writing Sheet**, and **Draft**) served on MCP App–capable hosts via eight app-only tools (`visibility: ["app"]`, including `essay_ui_source_set_title_casing` and `essay_ui_source_set_manual_citation` for the **Citations & Sources** tab, `essay_ui_draft_save_section` for Gate 1–checked free-edit section saves, and `essay_ui_delete_archived` for human-only Move to Trash confirmation of archived essays) and backed directly by `sequence.db`.
_Avoid_: Dashboard plugin, web portal, sidecar app

**Sequence Store**:
The cloud-sync-safe single-file SQLite database (`sequence.db` using `journal_mode=DELETE` and `synchronous=FULL` under `file_lock`) that atomically holds one sequence's contract, evidence catalog, claim graph, manuscript revisions, review verdicts, pending transactions, and provenance timeline with zero lingering sidecar files.
_Avoid_: Local cache, WAL database, state folder

**Pending Transaction**:
A durable unconfirmed preview (`pending_tx`) stored inside `sequence.db` bound to the active `ManuscriptIR` hash (`base_ir_sha256`) with no time-based expiry, so multi-day pauses or sudden shutdowns resume cleanly until the student confirms, edits, discards, or supersedes the draft.
_Avoid_: Session draft, expiring token, temporary confirm card
