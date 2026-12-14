# Essay Writer

A confirm-gated academic writing workflow that guides a student through research, drafting, independent review, and Word export while enforcing source grounding and Harvard Referencing.

## Language

**Sequence**:
A numbered essay, report, or reflective diary workspace tied to a module code and managed end-to-end across stages.
_Avoid_: Session, job, project

**Stage**:
One of the ten ordered steps in a sequence, from assignment analysis through final Word output.
_Avoid_: Phase, step, round

**Brief**:
The student's assignment instructions and optional mark scheme for a module, governing format, word band, and section shape.
_Avoid_: Prompt, spec, instructions

**Opened Source**:
A gathered local PDF whose actual page text, printed page numbers, author line, and publication year have been read to verify citations.
_Avoid_: Downloaded file, raw attachment, PDF document

**Canonical Source**:
A single distinct scholarly work identified by its stored identifier, canonical DOI, or normalized title, year, and author rather than list position or title alone.
_Avoid_: Paper record, citation row, source entry

**Gather Floor**:
The minimum number of distinct canonical sources required before writing, taken from the brief's stated count or eight works per 1,000 words when silent.
_Avoid_: Source quota, target count, search threshold

**Independent Review**:
The separate pass-or-fail verification gate at stages 6 and 9 that inspects the saved draft or opened Word file against gathered text and assignment requirements.
_Avoid_: Quality check, EQR audit, peer review

**Reviewer Seat**:
The physically isolated read-only MCP server (`essay-writer --reviewer`, with `--vnext --reviewer` accepted as a compatibility alias) authorized to inspect saved drafts and record an independent review verdict; the default 6-tool writer server (`essay-writer`) always refuses `essay_review`.
_Avoid_: Reviewer mode, grader role, reviewer persona

**Stage Launch**:
Preparing and starting one local file-work stage with its model, reasoning effort, guidance rules, and terminal stream.
_Avoid_: Host launch, cursor launch, shell wrapper

**Mac Deliverable Handoff**:
Copying finished Word files and source archives for a sequence or standalone file into the student's mounted Mac folder without modifying files in place.
_Avoid_: Build handoff, quarantine copy, loose transfer

**First-Run Setup**:
Installing an uploaded distribution, verifying its checksum, configuring the file-work host, and remembering the Mac handoff folder.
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

**Harvard Referencing**:
The Cite Them Right author-date citation and reference-list system enforced across in-text formatting, italicised reference runs, A–Z ordering, year-letter disambiguation, and final Word compliance verification.
_Avoid_: Bibliography style, citation formatting, ref style

**Citation Marker**:
A source-id placeholder (`[@S3]`, `[@S3, p. 12]`, `[@S3; @S7]`, or narrative `@S3`) written in drafts so Word export resolves exact in-text citations and reference entries from saved sources.
_Avoid_: Inline tag, citation token, short-id placeholder

**Roll-Forward**:
Creating a new numbered sequence version from an existing sequence by carrying forward kept sources, brief state, and confirmed structure while pruning dropped works.
_Avoid_: Version clone, sequence copy, carry-over

**Inherited Lock**:
A thesis, purpose, or structure commitment carried over from a prior version or confirmed stage that remains fixed unless explicitly reopened.
_Avoid_: Sticky lock, carried lock, legacy commitment

**Manuscript IR**:
The canonical, versioned intermediate representation of an essay's sections, sentence provenance, locked citation anchors, student seed notes, and revision log, sealed by a deterministic SHA-256 content hash (`ir_sha256`).
_Avoid_: Draft JSON blob, markdown state, serialized pack

**Stylometric Profile**:
A quantitative voice baseline computed from past student writing samples, imported Micro Writing Sheet notes, or a preset (measuring sentence-length distribution, clause depth, nominalization density, connector cadence, and citation integration) used to keep drafting consistent and check for register inflation.
_Avoid_: Tone prompt, writing persona, style template

**Micro Writing Sheet**:
A compact 1-page Microsoft Word sheet (`writing-sheet.docx`) scaled gently by target word count (`2` points up to 1,500 words, `3` points for 1,501–3,500, `4` points for 3,501–5,500, and `5–6` points above 5,500) where the student supplies rough bullets, broken sentences, or dictated notes that serve as both structural anchors and a live Voice Anchor.
_Avoid_: Full draft worksheet, essay template, rough-draft questionnaire

**Sequence Store**:
The cloud-sync-safe single-file SQLite database (`sequence.db` using `journal_mode=DELETE` and `synchronous=FULL` under `file_lock`) that atomically holds one sequence's contract, evidence catalog, claim graph, manuscript revisions, review verdicts, pending transactions, and provenance timeline with zero lingering sidecar files.
_Avoid_: Local cache, WAL database, state folder

**Pending Transaction**:
A durable unconfirmed preview (`pending_tx`) stored inside `sequence.db` bound to the active `ManuscriptIR` hash (`base_ir_sha256`) with no time-based expiry, so multi-day pauses or sudden shutdowns resume cleanly until the student confirms, edits, discards, or supersedes the draft.
_Avoid_: Session draft, expiring token, temporary confirm card
