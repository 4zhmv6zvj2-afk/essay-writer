# Essay workflow

Each assignment uses one module ID. A normal semester has around four essays (or more), and each sits in its own folder so nothing in `MOD1004AA` can be read as belonging to `MOD1011AA`.

- **Sole 8-tool MCP server:** Bare `essay-writer` exposes the 7 writer tools (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`) and `essay-writer --reviewer` exposes the 1 isolated reviewer tool (`essay_review`, read-only manuscript inspection with verdict-only writes; `--vnext` and `--vnext --reviewer` remain accepted CLI compatibility aliases). Targets dual-era MCP `2025-11-25` and `2026-07-28` (`outputSchema` + `structuredContent`, `<6 KB` startup instructions in `src/essay_writer/prompts/vnext/instructions.md`).
- **Workplace:** Essay Writer runs locally over stdio across **Antigravity App** (configured via `--attach-antigravity` in `docs/antigravity-setup.md`), **DeepSeek Harness** (configured via `--attach-dsh` in `docs/dsh-setup.md`), and **Grok Build** (configured via `--attach-mcp`). On macOS, deliverables copy cleanly to `~/Documents/Essay Bot/<module>/<essay id>/` (`src/essay_writer/install/mac_handoff.py`) with macOS quarantine and provenance attributes cleared on product-generated Word outputs.
- **Templates:** `docs/templates/review.md` (person review checklist) and `docs/templates/bot.md` (Essay Bot tone and setup guide), with share config in `docs/templates/essay-bot.share.json`.

```text
Essay-writer/<module>/                    shared module brief & materials
Essay-writer/<module>/versions/<n>/       sequence.db, sources/, writing-sheet.docx, compiled Word outputs
uploads/<module>/                         host-readable originals, shared by the module
```

Example module IDs are `MOD1011AA`, `MOD1008AA`, `RPT1008AA`, and `MOD1004AA`. A sequence ID combines the module code and a version number, such as `MOD1011AA-1`.

## Tool surface

| Tool | Seat | Purpose |
| --- | --- | --- |
| `essay_project` | Writer (`essay-writer`) | Manage essay projects: list, create, resume (including surviving unconfirmed previews), clone, archive, unarchive, delete, export, or import. |
| `essay_intake` | Writer (`essay-writer`) | Read briefs and mark schemes (including referencing style detection for Harvard (Cite Them Right, UK), Harvard (Australian / UNSW), and APA 7th Edition), save the assignment contract, manage student voice profiles, and upload assignment files. |
| `essay_research` | Writer (`essay-writer`) | Search academic catalogues, download remaining papers, check and open downloaded sources, summarise and critically review sources, save or prune verified evidence, and save/lint the non-templated claim graph. Never guess or fabricate missing bibliographic fields (omit unknown fields instead of sending placeholders such as 'Unknown' or 'N/A'; sources marked source_origin='unverified' are refused). |
| `essay_draft` | Writer (`essay-writer`) | Create/import Micro Writing Sheets as live voice anchors, fetch 1-section drafting slices, stage/commit sections with unified gates, resolve previews, acknowledge word count, run gate audits, and check citation-safe word-limit trims. |
| `essay_compile` | Writer (`essay-writer`) | Preview compile readiness, deterministically compile a reviewer-sealed draft into final Word deliverables (plus automatic Track Changes on Version 2+), or generate an on-demand read-only Word Track Changes comparison between any two saved versions. |
| `essay_system` | Writer (`essay-writer`) | Zero-terminal maintenance in plain chat: check health, run setup, check or apply updates, create/list/restore backups, pack a privacy-scrubbed support zip, and copy finished Word deliverables to Documents. |
| `camp_cite` | Writer (`essay-writer`) | Standalone referencing tool (no essay project required): list supported styles (Harvard (Cite Them Right, UK), Harvard (Australian / UNSW), and APA 7th Edition), generate formatted in-text citations and References lists with formal verdict and diagnostics (offline by default, optional .docx export), check a Word (.docx) document or text draft for citation-reference matching, ordering, and style lints, convert citations and references between supported styles, or preview bounded bibliographic metadata from a local PDF (offline by default, no sidecar writes). Never guess or invent missing bibliographic fields: omit unknown fields instead of placeholder strings like 'Unknown' or 'N/A', and tag unconfirmed metadata with source_origin='unverified'. |
| `essay_review` | Reviewer (`essay-writer --reviewer`, read-only inspect / verdict-only writes) | Isolated independent review tool. Inspect a saved draft read-only and record a review verdict bound to the inspected draft hash. |

## Five deterministic phases & streamlined 2-stop happy path

Every new essay moves through five deterministic phases tracked inside one `sequence.db` file (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, zero lingering `-wal`/`-shm` sidecars in iCloud Drive, OneDrive, or Dropbox):

1. **`INGEST_CONTRACT`** — Capture the assignment question, genre (`essay`, `report`, or `reflective_diary`), word band, required headings, rubric criteria, cover-page rules, referencing style (`harvard_ctr`, `harvard_au`, or `apa7`), and silent writing voice profile lookup (`essay_intake`). Immediately present a plain-language brief summary right after `read_brief` and proceed to Phase 2 without pausing unless the brief has real ambiguity or student choices.
2. **`EVIDENCE_GRAPH`** — Search academic databases (`essay_research(action="search")`), fetch leftover open-access PDFs (`download_remaining`), verify downloaded full-text PDFs on disk (`check_pdfs`, `open_source`, `save_evidence`), add a verified local PDF source during Phases 2–4 without resetting Stop 1 (`add_pdf`), expand references (`snowball`), remove unused sources (`prune_evidence`), and build a non-templated `ClaimGraph` (`save_claim_graph`, `lint_claim_graph` spotlighting where opened papers disagree).
   - **Stop 1 — Combined plan approval & optional Micro Writing Sheet:** Student reviews the brief recap, section argument plan, key sources, and source disagreement spotlight, then confirms — either `(Recommended)` approving (`essay_research(action="approve_plan")`) to add quick notes on the Micro Writing Sheet, or 1-click approving and skipping the sheet atomically (`essay_research(action="approve_plan", skip_writing_sheet=true)`) to start drafting right away while plain-academic checks stay active.
   - **Stop 2 (conditional) — Library PDF download:** Triggered only when fewer than `gather_floor` full-text PDFs are downloaded on disk (`check_pdfs` reports `needs_student_download=True`).
3. **`MICRO_SHEET_AND_DRAFTING`** — When the student picks the recommended Micro Writing Sheet at Stop 1, capture their live Voice Anchor via a length-scaled Micro Writing Sheet (`2`/`3`/`4`/`5–6` short writing notes via `writing_sheet_create` + `writing_sheet_import`, filled either in Microsoft Word `writing-sheet.docx` or directly in the Companion UI **Writing Sheet** tab, or `writing_sheet_skip` if skipped later); if they picked `approve_plan(skip_writing_sheet=true)` at Stop 1, drafting unlocks immediately. Draft section-by-section using fresh 1-section page-anchored context slices (`next_section` → `commit_section`, supporting optional structured `visuals` tables/figures and flagging non-blocking unanchored citations as you write), plus read-only `trim_check` before shortening cited prose.
4. **`VERIFY_AND_REVISE`** — Run the unified 4-group deterministic gate pipeline (`essay_draft(action="gates")`: Citation & Source Integrity, Contract & Structure, Student-Voice & Anti-Inflation Guard, and Sliding-Window Stylometric Audit), optionally paired with semantic plan/claim auditing (`essay-writer --set-audit on` when a neural decision provider is configured; see `docs/decision-reranker-setup.md`), then run independent review on the separate `essay-writer --reviewer` server (`essay_review(action="inspect")` for read-only manuscript inspection → `essay_review(action="record_verdict")` with matching `ir_sha256`, guarded by `review-stale-draft`, for verdict-only writes; fresh-context independence relies on the host launching a fresh reviewer session, and `--no-reviewer` remains available for separate host profiles). The reviewer audits paraphrased claim-to-source support against opened PDF excerpts (`claim_support_notes`) and provides qualitative rubric-gap feedback (`examiner_summary` — refusing numeric marks out of 100 or predicted grades with `rubric-numeric-score-forbidden`). Required gate blockers and blocker claim contradictions automatically prevent a PASS verdict, and Stage 4 surfaces an honest two-line check split (**File check** vs. **Claim check**).
   - **Stop 4 — Final draft approval:** After independent review seals PASS on the exact `ir_sha256`, the student reads the two-line check, concise 2–4 sentence qualitative rubric briefing, and reviewed draft, then confirms (`essay_compile(action="approve_draft")`).
5. **`COMPILE`** — Zero-LLM deterministic compilation (`essay_compile(action="compile")`) produces:
   - `<module>-final.docx` (clean submission copy with formatted citations and alphabetical References list in the essay's chosen style — UK Harvard, Australian Harvard, or APA 7th — OOXML-valid, Arial 12, 1.5 spacing, justified, brief-matched cover and page numbers)
   - `<module>-findings.docx` (review rubric and findings summary)
   - `<module>-comments.docx` (draft with revision/review notes)
   - `<module>-provenance.json` (verifiable audit trail ending with `"compiled"`)
   - `<module>-evidence-map.html` (private local zero-JS HTML reference-to-PDF map for self-checking only — never embedded in `<module>-final.docx` or copied to Documents)
   - `<module>-track-changes-v<N-1>-to-v<N>.docx` (Version 2+ only — automatic separate Word Track Changes comparison against the previous version, leaving `<module>-final.docx` clean; students can also compare any two saved versions on demand via `essay_compile(action="track_changes", from_version=..., to_version=...)`)
   - **Chat-only AI-Use Declaration:** Immediately after compiling, chat presents a plain-English `ai_use_declaration` summary to paste into a course's AI-disclosure box when required — never inserted into `<module>-final.docx`.
   - **Automatic per-version archiving:** Compiling freezes only that finished version (`version_archived=1`, visible as `Completed (archived)` and strictly read-only) while leaving the module open so a new version can be started anytime without altering the approved Word file.

## Companion UI (MCP App)

On MCP App–capable hosts (such as **Antigravity App** and **DeepSeek Harness (`dsh`)**), bare `essay-writer` also serves the 4-tab SEP-1865 Companion UI resource (`ui://essay-writer/sources.html`, `text/html;profile=mcp-app`) backed by eight tools marked `visibility: ["app"]`: `essay_ui_sources_state`, `essay_ui_source_set_title_casing`, and `essay_ui_source_set_manual_citation` (**Progress & Review** and **Citations & Sources**), `essay_ui_writing_sheet` (**Writing Sheet**), `essay_ui_draft_state`, `essay_ui_draft_edit_sentence`, and `essay_ui_draft_save_section` (**Draft**), and `essay_ui_delete_archived` (human-confirmed Move to Trash / Recycle Bin for archived essays). `visibility: ["app"]` is a host-enforced MCP Apps visibility hint rather than server-side authorization over the shared writer stdio connection, while server-side guards still enforce plan approval (`save`/`autosave`/`skip`), archived-version locks, live `UNSUPPORTED_SECTION` manual-citation checks, locked `@S#` citation markers, Gate 1 free-edit checks, `expected_ir_sha256` optimistic concurrency, and native OS confirmation on `essay_ui_delete_archived`. It features a split module selector with an auto-hiding version selector, automatic light/dark theme sync, 3-language UI chrome (`en`, `zh-HK` / `yue`, `zh-CN`), and citation-locked inline sentence editing (`expected_ir_sha256`). See `docs/companion-ui.md` for screenshots and details.

## Single-database persistence & previous-version safety

- New essays write exclusively to `sequence.db` plus ordinary visible student files (briefs, downloaded PDFs, `writing-sheet.docx`, and compiled Word deliverables). Never creates legacy `state.json`, `draft.json`, `sources.json`, `tracking/stage.json`, or `.drafts/`.
- Time-unlimited `pending_tx` previews survive multi-day breaks or sudden app restarts and resume cleanly in a fresh chat via `essay_project(action="resume")`. If the underlying draft changes before confirmation, confirming a stale preview refuses cleanly (`tx-stale`).
- Directories without `sequence.db` are ignored by project discovery and left untouched on disk.

## Hard evidence & citation rules

- **Opened-on-disk proof:** Every source saved via `essay_research(action="save_evidence")` must exist as a real non-symlink file inside the essay folder, is opened locally via `pypdfium2` (or text extraction) to record its `file_sha256` and verified `printed_pages`, and cannot cite fabricated quotes, unprinted pages, or retracted sources.
- **Markers only in drafts:** Draft prose uses strict `[@S#]` / `[@S#, p. N]` / `@S#` markers; raw author-year citations and writer-authored References sections are blocked deterministically by Gate 1 (`citation-raw-author-year`, `citation-references-from-model`).
- **Word-only & anonymous-marking rules:** Output is `.docx` only. Student names are omitted unless required by the brief; required registration numbers are stored once and never invented. Word counts outside the assignment band block compile until explicitly acknowledged by the student (`acknowledge_word_count`).
- **Free look-ups & honest status:** OpenAlex, Crossref, doi.org, and Unpaywall fill blank metadata fields on opened sources only; author, year, and quotes always come from the opened file. Refused or skipped provider lookups are reported plainly.
- **Optional smarter paper filtering:** Built-in deterministic relevance ranking runs free out of the box. Students who want optional neural paper reranking (in `auto` order: Google AI Studio, TypeSafe AI `jev-1.16.0`, OpenRouter, or Google Cloud `gemini-decision-2`) and optional semantic plan/claim auditing (`essay-writer --set-audit on|off`) can configure them privately via `essay-writer --set-keys`; see `docs/decision-reranker-setup.md`.
- **Referencing rules:** See `docs/referencing-harvard.md` (Cite Them Right, 13th ed.), `docs/referencing-harvard-au.md` (Australian / UNSW), and `docs/referencing-apa.md` (APA 7th Edition).

## Zero-terminal maintenance (`essay_system`)

Students run all maintenance actions directly from chat via `essay_system`:

- `health` — server readiness, installed version, active providers (including zero-network `decision_reranker` status), and projects on disk.
- `setup` — workspace paths and search provider credentials (`CONSENSUS_API_KEY`, `OPENALEX_API_KEY`, `ESSAY_WRITER_UNPAYWALL_EMAIL`).
- `update` — check for GitHub releases (`mode="check"`) or apply updates (`mode="apply"`, with a pre-update notice reminding students to finish any in-progress older-format essays first; CLI equivalents: `essay-writer --check-update` and `essay-writer --update`).
- `backups` — native SHA-256-verified `sequence.db` snapshots (`create`, `list`, `restore` with `pending_tx` confirmation).
- `copy_to_documents` — copy compiled Word deliverables to the configured Documents folder with macOS quarantine clearing.
- `set_language` — persist the student's interface and popup language (`en`, `zh-HK`, `yue`, or `zh-CN`) for localized native confirmation popups; students using Hong Kong Traditional Chinese, Cantonese, or Simplified Chinese can chat in their own language while compiled Word `.docx` essays stay in academic English.
- `support_bundle` — pack a mode-`0600` privacy-scrubbed `support.zip` including a redacted `sequence-snapshot.json` (zero personal paths, API keys, or tokens).

## Rolling forward, deleting & handing off essays

- **Roll-forward (`essay_intake(action="upload_file", rollForward=true)` and `essay_project(action="clone")`):** Starts a fresh version (`<module>-<n+1>`) from an edited Word `.docx` (stripping the cover page and compiled reference list, re-linking recognized author-date citations (UK Harvard, Australian Harvard, or APA 7th) back to verified `@S#` sources, and letting Stage 4 gates flag unrecognized hand-typed citations) or from the saved parent draft while leaving frozen parent versions byte-for-byte untouched. Clears old review verdicts, final approval, compiled deliverables, and archive flags. Supports reopening at **Stage 4 (Verify and revise, default)** or **Stages 1–3**; jumping directly to Stage 5 / Compile / Complete / Archive is refused (`invalid-roll-forward-stage`). Pass `fresh_start=true` on `essay_project(action="clone")` when a student asks to redo or start over: it opens Version `N+1` at **Stage 2 (Evidence and plan, default)** or **Stage 1 (Brief and voice)** when changing the brief or voice, keeping the brief, voice profile, common/research files, saved sources, and unbroken append-only provenance while clearing the old argument plan, writing sheet, draft, review verdicts, `first-draft.md`, and `*-track-changes-*.docx` (edited `.docx` uploads and Stages 3–5 are refused). On popup-capable hosts, triggers a native `roll_forward` (or `reopen_module_roll_forward` when the module was manually archived) Form Elicitation popup with durable chat fallback.
- `essay_project(action="export" | "import")` moves an essay between Antigravity App, DeepSeek Harness (`dsh`), Grok Build, and Grok Bot using a manifest-verified zip bundle without overwriting existing versions.
- `essay_project(action="delete")` previews workspace and local deliverable paths first and requires explicit confirmation before removing anything (and never deletes an archived completed version).

## Photos

A PNG, JPEG, GIF, or WEBP image can be prepared locally via `essay-writer --read-photo PATH` (`essay_writer.brief.vision.prepare_photo`). Empty or damaged photos are refused cleanly.

## Out of this tool

Slack, a friend-bot template, paid resolvers, and PDF as the output.
