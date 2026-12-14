# Architecture

Essay Writer is a model-assisted, confirm-gated essay workflow served over MCP. Chat front ends (**Essay Bot** on Grok Bot and **Antigravity App** on macOS) call the tools, while the package owns stages, file state, validation, portable sequence handoff, and Word output.

## Layout

- `src/essay_writer/` — the package.
  - `server.py` — MCP entry point, seat briefing assembly (`seat_reading`), and tool registration via `tool_reply.py`.
  - `tool_reply.py` — single MCP tool reply envelope, speech/progress shaper, curtain filter, standing heading, first-run review intro, defensive refusal `next` fallback, and mount layer (`writer` mode for all `build_server()` doors including `essay_intake` image layering, and `reviewer` mode for `essay_review` on `build_review_server()`).
  - `tools.py` — tool catalogue and descriptions.
  - `stages/` — stage pipeline orchestration, state, notes, settings, launch, and writing-basics subpackage (`follow_up.py`, `late_chain.py`, `next_step.py`, `stage7.py`, `stage_context.py`, `stage_launch.py`, `stage_llm.py`, `stage_notes.py`, `stage_run.py`, `stage_state.py`, and `writing_basics.py`):
    - `stage_run.py` — stage orchestrator holding `essay_stage` and its branch helpers (confirm path, stage body builder, draft/save replies, landing helpers, and held/refused replies). Card-only and inherited-lock paths are invoked directly; see [Stage flow](#stage-flow).
    - `stage_state.py` — public stage progress state machine (`Pointer`, `commit_pointer`, waiting-card/revisit/advance/room transitions), atomic save log (`STAGE_COMMIT`), `fcntl` stage lock, and inherited stage 2/3 lock snapshots and resolution.
    - `stage_llm.py` — stage settings, auto-start transitions, and prompt assembly.
    - `stage_context.py` — typed pipeline structures (`StageArgs`, `StageContext`, `ConfirmState`), with `StageContext` forwarding call arguments directly to `args`.
    - `stage_notes.py` — leaf tracking-note renderer and look reader (no imports of `stage_state.py` or writes to the progress record or save log).
    - `next_step.py` — single writer for `next` sentences on non-refusal `essay_stage` replies (upload notices, stage 7 prompts, confirm-card/stage-next speech helpers, mid-run status, and Confirm stripping during file work). Replies that only repeat a sentence already chosen call `write_stage_next` directly. Other reply modules (`research/search`, `workspace/copy`, `install/setup`, `workspace/intake`, `word/review`, `workspace/projects`, `research/research`, `word/word`, `word/validate`, `stages/follow_up`, `research/downloads`, `stages/late_chain`, `tool_reply`, `student_voice`) format their own next sentences, while every refusal across all modules (including `specialists/grok_bot.py`) supplies an explicit plain-English `next` sentence through `workspace/confirm.py:refuse(..., *, next: str)`, backed by `tool_reply.ensure_refusal_next` as the defensive MCP-boundary fallback for raw error dicts.
  - `brief/` — assignment brief parsing, contracts, cover specs, mark schemes, Basics-opening rubric summaries (`basics_opening.py`), reflective diary, and photo vision subpackage (`assignment_gate.py`, `basics_opening.py`, `brief_checks.py`, `brief_contract.py`, `brief_io.py`, `cover_spec.py`, `diary.py`, `mark_scheme_fit.py`, `outline_primary.py`, `programme.py`, and `vision.py`), with zero imports from `word/` and pure leaves (`brief_io.py`, `diary.py`, `cover_spec.py`, `brief_contract.py`) sitting strictly below `assignment_gate.py`.
  - `citations/` — Harvard referencing, annotation prose validation, citation limits, marker parsing, source verification, and opened-source reading subpackage (`annotation_prose.py`, `citation_limits.py`, `cite_open.py`, `harvard/`, `not_in_sources.py`, `referencing_guide.py`, `shorter_citations.py`, `textutil.py`, and `writer_markers.py`):
    - `cite_open.py` — single opened-source and gathered-document reader owning `extract_pdf_pages`, `cached_pdf_text_path`, `read_gathered_text`, and `open_for_citation` over one shared `extracted-text/` sidecar cache and `pdf-read-gaps.json` masking/blank-page pipeline (serialized under `PDFIUM_LOCK` and keyed on `(source, mtime_ns, size, gaps)`).
    - `harvard/` — pure Cite Them Right author-date core (`HarvardCatalog`, `format_reference`, `style_reference_line`, `normalize_author`, `page_value_kind`, and lazy `.docx` projection/verification via `_docx.py`), sharing leaf author primitives from `research/sources.py` with zero `python-docx`, `cite_open`, `saved_sources`, `citation_limits`, `workspace`, or `word` imports at load time.
    - `writer_markers.py` — single strict 1-based `@S([1-9]\d*)` citation marker parser (`parse_markers`, `check_writer`, plus `has_markers`, `marker_ids`, `mask_markers`) and author-year/reference-line guards.
    - `annotation_prose.py` — Stage 4a/4b annotation and critical-review prose validators and format rules shared by `research/research.py` and `word/essay_draft.py`.
    - `not_in_sources.py` — gathered-source intake, lookup reconciliation (delegating personal-author parsing to `research/sources.py`), and claim verification over `cite_open.py`'s public reader interface.
  - `domain/` — pure zero-I/O leaf package (`ir.py`, `stylometry.py`, `manuscript_codec.py`) owning the canonical typed IR (`AssignmentContract`, `StylometricProfile`, `EvidenceCatalog`, `ClaimGraph`, `StudentSeedNote`, `SectionIR`, `ManuscriptIR` with SHA-256 content seal, `GateFinding`, `RevisionTicket`, `ReviewVerdict`, and time-unlimited `PendingAction`), Micro Writing Sheet length scaling (`2`/`3`/`4`/`5–6` points), sliding-window stylometric and anti-template auditing, student-voice anti-inflation checks, and lossless pack/markdown codecs.
  - `store/` — cloud-sync-safe single-file SQLite sequence store (`sequence_db.py`) owning `sequence.db` (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, short-lived open→commit→close transactions under `workspace/durable.py:file_lock`, zero lingering `-wal`/`-shm`/`-journal` sidecars), read-only SQLite access (`?mode=ro` + `PRAGMA query_only = ON`) for the isolated reviewer seat, time-unlimited `pending_tx`, persisted `word_count_acknowledged`, atomic backup/restore byte helpers, legacy migration, and scrubbed debug snapshots.
  - `engine/` — zero-MCP workflow core (`fsm.py`, `gates.py`, `reviewer.py`, `compiler.py`):
    - `fsm.py` — deterministic 5-phase state machine (`INGEST_CONTRACT` → `EVIDENCE_GRAPH` → `MICRO_SHEET_AND_DRAFTING` → `VERIFY_AND_REVISE` → `COMPILE`), fresh 1-section context slices (`next_section_slice`), multi-day/post-shutdown resume (`resume_status`), live Voice Anchor blending (`apply_micro_writing_sheet`), and the pluggable `SectionExecutor` protocol (`HostSliceExecutor` default).
    - `gates.py` — unified single-pass 4-group deterministic gate pipeline (citation & source integrity, contract & structure, student-voice anti-inflation, and sliding-window stylometric/anti-template audit).
    - `reviewer.py` — read-only independent review context assembly (`SequenceStore.open_readonly`) and cryptographic `ir_sha256` verdict sealing.
    - `compiler.py` — deterministic zero-LLM compiler turning a reviewer-sealed `ManuscriptIR` into `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json`.
  - `mcp/` — thin dual-era MCP (`2025-11-25` + `2026-07-28`) transport shell (`server_vnext.py`, `confirm_mw.py`) exposing the 7-tool vNext surface (`--vnext` 6 writer doors + `--vnext --reviewer` 1 physically isolated read-only reviewer door) with JSON Schema `outputSchema` + `structuredContent`, plain-English student replies, zero-terminal `essay_system` maintenance, central `pending_tx` confirmation middleware (capability-gated `elicitation/create` Form mode with chat fallback), `<6 KB` startup instructions (`prompts/vnext/instructions.md`), and zero deprecated `sampling/createMessage` or `roots/list` calls.
  - `diagnostics/` — diagnostics, health, debug logging, incident logging, unified operator events, redaction core, and pack backup subpackage (`build_status.py`, `debug_log.py`, `health.py`, `incident.py`, `operator_event.py`, `pack_backup.py`, and `redaction.py`), with `health.py` reporting read-only `sequence.db` status when present and `pack_backup.py` capturing and safely restoring `sequence.db` alongside sequence snapshots:
    - `redaction.py` — zero-cycle leaf owning debug flags/paths, secret redaction (`scrub`, `redact_text`, `redact_bytes`, `secret_values`), cover-audit fields, and land/ferry metadata below `health.py`, `operator_event.py`, and `debug_log.py`.
    - `operator_event.py` — unified closed-record `OperatorEvent` schema, door/handoff event builders (absorbing the retired `ml_events.py`), and private JSONL/text sink.
  - `install/` — setup, first-run bootstrap, host attach, Mac handoff, and update subpackage (`first_run.py`, `first_run_install.py`, `first_run_host.py`, `first_run_mac.py`, `host_env.py`, `python_bootstrap.py`, `quarantine.py`, `setup.py`, `update.py`, `antigravity_plugin.py`, and `mac_keys_dialog.py`):
    - `antigravity_plugin.py` — zero-terminal Antigravity App plugin writer (`plugin.json`, absolute-path stdio `mcp_config.json`, and `skills/essay-writer/SKILL.md` under `~/.gemini/config/plugins/essay-writer`, removing any legacy `rules/AGENTS.md` on re-attach). Defaults to `vnext=True` — emitting `--vnext` for `essay-writer`, `--vnext --reviewer` for `essay-reviewer`, and rendering `prompts/vnext/antigravity_skill.md` for the 7-tool vNext surface — while keeping `vnext=False` available for the legacy 10-stage skill (`prompts/install/antigravity.md`). Antigravity loads the skill on demand only for essay, report, or reflective diary chats, never coding or unrelated chats, rather than applying rules globally, and the legacy skill pairs `ask_question` pop-ups and `(Recommended)` defaults with mixed portable orchestration and no hardcoded model codenames: two-tier `run_workflow` screening and PDF reading at Stage 4a and Stage 4b on `flash_lite`/`flash` with parallel `flash` `invoke_subagent` fallback, an argumentative-tension-triggered Post-4b debate `swarm` skipped on reflective diaries, purely descriptive reports, or `student-outline.md` locked outlines, single-writer Stage 5 drafting and Stage 8 editing on `inherit`, fresh-context `flash` `invoke_subagent` Stage 6 independent review, and isolated Stage 9 final independent review via a fresh Stage 9 `invoke_subagent` on `inherit` with any isolated review `swarm` spawned inside a fresh Stage 9 `invoke_subagent` on its own clean board (never reusing the main chat's swarm board) using runtime `swarm(action="models")` tiering.
    - `mac_keys_dialog.py` — macOS native StandardAdditions dialog helper (`--set-keys`) that collects optional search credentials privately on-device and stores them in `setup.secrets.json` (`0600`).
  - `research/` — research planning, academic search, source identity, resolvers, search-record persistence, and open-copy download subpackage (`databases.py`, `download_state.py`, `downloads.py`, `min_sources.py`, `papers_to_download.py`, `research.py`, `resolvers.py`, `safe_url.py`, `saved_sources.py`, `search.py`, `search_state.py`, and `sources.py`):
    - `search_state.py` — single owner of `search-results.json` persistence, gather-floor queries, prior PDF lookup rows, and whitespace-safe DOI lookup verification (`verified_doi_lookup_field`) below `search.py`, `research.py`, `downloads.py`, `min_sources.py`, `saved_sources.py`, and `citations/not_in_sources.py`.
    - `downloads.py`, `download_state.py` — open-copy PDF downloading and confirm-gated leftover collection (`run_downloads`, `leftover_addresses`, `download_leftovers`, `essay_download_leftovers`) behind the `Fetch` port seam, backed by `download_state.py` (`load_download_state`, `save_download_state`, `SavedPdfIndex`, `pdf_stem`, and chat links cards) with zero `python-docx` imports anywhere under `research/`.
    - `safe_url.py` — outbound network opener enforcing public http(s) addresses, redirect re-validation, and per-caller byte caps.
    - `saved_sources.py` — saved sources written for a sequence when stage 4b completes (retaining short IDs, stored file IDs, lookup metadata, and structured authors).
    - `sources.py`, `min_sources.py`, `papers_to_download.py` — canonical source identity (`SourceRecord`, `mint_source_id`, `same_source`), gather floors, cited-work counts, and download-set filtering against the saved plan.
  - `word/` — Word document rendering, draft evaluation, draft validation, revision, mechanical gates, writing sheets, saved-draft reading, review state, and independent review subpackage (`docx_primitives.py`, `draft_from_review.py`, `draft_length.py`, `draft_record.py`, `essay_draft.py`, `gates.py`, `reference_gates.py`, `review.py`, `review_state.py`, `revise.py`, `saved_draft.py`, `validate.py`, `word.py`, `word_log.py`, and `writing_sheet.py`):
    - `draft_record.py` — single draft evaluation, single-pass Stage 5 first-draft checking (`finish_first_draft`, `first_draft_unreadable`, `first_draft_below_minimum`), and word-band module (`prepare_draft`, `evaluate_word_band`, `band_edges`) backed directly by `HarvardCatalog` and `brief/assignment_gate.py` (absorbing the retired `specialists/writer.py`).
    - `saved_draft.py` — single reader for Stage 5 saved first drafts (`saved_first_draft_text`, `intact_saved_first_draft`) and `.docx` / `first-draft.md` / `draft.json` fallbacks below `word/word.py`, `word/review.py`, and `stages/stage7.py`.
    - `review_state.py` — read-only Independent Review verdict store and opened-Word reader (`eqr_record`, `eqr_verdict`, `submit_pass_unlocked`, `final_review`, `open_finished_word`, `read_submit_word`, `essay_record_fingerprint`, `stored_review_word_hashes`) cleanly below `word/word.py`, `word/review.py`, `stages/`, and `workspace/`.
    - `review.py` — independent review (`essay_review`), opened-Word checks, top-band marking, and findings notes (one-way down into `word/word.py`, `word/review_state.py`, and `word/saved_draft.py`).
    - `validate.py`, `gates.py`, `citations/not_in_sources.py` — draft validation, Word-pack contract refusals (`word_contract_refusal`, `named_heading_issues`, `missing_title_fields`), citation integrity gates, and `not-in-sources` enforcement.
    - `word.py`, `reference_gates.py` — Word `.docx` generation, formatting, atomic `.docx.tmp` replacement, and Sequence/Reviewer Seat Harvard reference gates (`resolve_sequence_references`, `stage10_reference_block`, `check_writer_references`, `clear_review_references`).
    - `writing_sheet.py` — 1-page Microsoft Word writing-sheet generator, extractor, and confirm-gated MCP tool (`essay_writing_sheet`) supporting typing or Microsoft Word Dictate, length-scaled Micro Writing Sheet point guidance, Mac deliverable mirroring, outline-locking import into `student-outline/writing-sheet-draft.md`, and atomic `StudentSeedNote` + blended Voice Anchor persistence into `sequence.db` via `engine/fsm.py:apply_micro_writing_sheet`.
  - `workspace/` — workspace paths, durable storage, setup secret store, confirm, project, version, roll-forward, state, intake, voice-profile, and handoff subpackage (`confirm.py`, `copy.py`, `durable.py`, `files.py`, `fingerprint.py`, `intake.py`, `known_paths.py`, `new_version.py`, `paths.py`, `projects.py`, `roll_forward.py`, `sequence_handoff.py`, `setup_store.py`, `state.py`, `user_place.py`, and `voice_profile.py`):
    - `durable.py` — zero-internal-import leaf owning atomic file replacement (`replace_bytes`, `replace_text`, `replace_secret_bytes`, `replace_secret_text`), the sole POSIX `fcntl` cross-process lock primitive (`file_lock`, `try_flock_nonblocking`, `unlock_fd`, `require_fcntl`), JSON helpers (`read_json`, `write_json`, absorbing the retired `records.py`), and checkout-write guards (`repo_root`, `RepoSaveRefused`, `repo_save_refused`, `refuse_repo_write`).
    - `setup_store.py` — single-owner leaf store for `setup.secrets.json` (`0600` atomic writes, `setup_lock`, `update_setup_secrets`, `read_setup_secret`, `SETUP_SENSITIVE_FILES`, `safe_beside_mirror_dir`, `candidate_secret_files`) and Consensus status predicates below `install/`, `research/`, and `diagnostics/`.
    - `confirm.py` — draft-then-confirm ledger (`save_draft`, `confirm_ready`, `previewFingerprint` binding), `guard_write_door`, and `refuse(..., *, next: str)`, requiring an explicit non-empty plain-English `next` sentence on every refusal across all modules (including `specialists/grok_bot.py`), with `tool_reply.ensure_refusal_next` as the defensive MCP-boundary fallback for raw error dicts.
    - `roll_forward.py` — single owner of `roll-forward.json` persistence and kept-paper matching below `workspace/new_version.py`, `research/downloads.py`, `word/essay_draft.py`, and `stages/stage_state.py`.
    - `state.py` — single owner of sequence `state.json` persistence, `research_index`, non-raising `inspect_state`, `state_lock`, and guarded POSIX `require_fcntl()` below `workspace/projects.py`, `workspace/intake.py`, `citations/not_in_sources.py`, `citations/citation_limits.py`, `diagnostics/health.py`, `word/validate.py`, `word/word.py`, and `stages/stage_state.py`.
    - `sequence_handoff.py` — confirm-gated portable sequence export and verified import (`essay_handoff`) between Grok Bot and Antigravity App.
    - `voice_profile.py` — standalone per-student voice-profile store (`<app_root>/voice-profile.json`), preset and scrubbed sample excerpt extraction, style-only prompt rendering, and confirm-gated MCP tool (`essay_voice_profile`).
  - `specialists/` — writer and front-office helpers.
- `tests/` — behaviour tests and synthetic fixtures.
- `docs/` — operator, setup, and writing guides.
- `src/essay_writer/_vendor/` — vendored bootstrap core pinned by `VENDOR.json`.

## Package modules

Every product module under `src/essay_writer/` is named here.
`__init__.py` is the package marker and `__main__.py` is the `python -m` entry.
They are not product modules. `brief/`, `citations/`, `diagnostics/`, `domain/`, `engine/`, `install/`, `mcp/`, `research/`, `specialists/`, `stages/`, `store/`, `word/`, and `workspace/` are subpackages, already named in Layout.

- `model_contract.py`
- `prompt_content.py`
- `prompt_loader.py`
- `runtime_data.py`
- `server.py`
- `shells.py`
- `student_turns.py`
- `student_voice.py`
- `tool_reply.py`
- `tools.py`

## Sources

`sources.py` is the single source of truth for a stored work and imports nothing from the rest of the package. `SourceRecord` models each work, `mint_source_id` keeps an existing ID (or valid supplied ID) before minting a new one, and `same_source` matches by ID, locator, canonical DOI, or normalized title/year/author (never title alone, and distinct DOIs stay separate).

`saved_sources.py` reads already-stored file IDs and lookup metadata without minting duplicates. `min_sources.py` enforces the gather floor: a stated source count is that floor, while a silent brief uses eight works per 1,000 words, rounded up, counting distinct works using `sources.py` identity. `papers_to_download.py` computes cited-work bounds and selects the download set that fits the saved plan after works that do not fit the assignment question are dropped. Saved sources, Harvard checks, and gather logic all call these helpers; opened PDFs still run a separate filename-token check that does not define identity.

## Entry points and lockfiles

- **Bootstrap vs. installed setup:** Root `first_run.py` selects or provisions Python before the package can be imported and hands off to `essay_writer.install.first_run`. Inside `src/essay_writer/install/`, `first_run.py` owns CLI parsing and dispatch and delegates to `first_run_install.py` (install/update + Grok Build installer), `first_run_host.py` (Grok Build config attach), `first_run_mac.py` (Mac handoff), and `antigravity_plugin.py` (Antigravity App plugin attach via `--attach-antigravity`), while `host_env.py` holds the shared host probes, `pip_install_command` (`uv pip` fallback for unseeded `.venv`s), and residuals cleanly below them.
- **Portable handoff:** `workspace/sequence_handoff.py` implements `essay_handoff` for confirm-gated sequence export and manifest-verified import between Grok Bot and Antigravity App.
- **Stage launch:** `stages/stage_launch.py` launches Grok Build stages using `stages/stage_llm.py` (`stage_settings`) inside a pseudo-terminal child, while Mac deliverable handoff (`build_deliverable_handoff`, `write_stage_deliverables`) lives in `install/first_run_mac.py`.
- **Leaf seams:** `brief/cover_spec.py` owns universal cover-page specification, title sanitising, cover-field resolution, residue/identity checks, and page layout, while `brief/diary.py` owns strictly reflective-diary signals, entry parsing, and section plans, and `word/essay_draft.py` owns `annotation.docx`, `download-list.docx`, `papers.zip`, critical-review Word generation, and chat Word/zip handoff (`write_download_list`, `write_download_deliverables`); `word/docx_primitives.py` owns shared Word document formatting, title clamping, and sequence-ID `.docx` token rewriting (`rewrite_docx_token`); `workspace/roll_forward.py` owns `roll-forward.json` persistence and kept-paper matching below `workspace/new_version.py`, `research/downloads.py`, `word/essay_draft.py`, and `stages/stage_state.py`; `research/download_state.py` owns `download-run.json` persistence, canonical saved-PDF matching (`SavedPdfIndex`, `pdf_stem`), and chat links-card formatting below `research/downloads.py`, `word/essay_draft.py`, `workspace/known_paths.py`, and `workspace/new_version.py`; and `word/word_log.py` holds pack hydration, quiet middle-step formatting, and product logging below `word/word.py`, `stages/late_chain.py`, and `word/reference_gates.py`.
- **Lockfiles:** `uv.lock` is the developer lockfile used by `uv sync`; `requirements-ci.txt` pins CI; `requirements-build.txt` pins build tools; and `requirements-runtime.txt` pins runtime packages for verifiable manual installs.
- **Reproducible releases:** `SOURCE_DATE_EPOCH` comes from the tagged commit, and the release workflow runs two builds requiring identical SHA-256 digests before signing or uploading.

## Vendored bootstrap

The bootstrap core is vendored verbatim from `python-mcp-bootstrap` (`VENDOR.json` pins `v0.3.4`, commit `0fcc374`, and its SHA-256). If `.venv` or the MCP dependency is missing later, rerunning `python first_run.py` re-enters the same bootstrap; downloading Python still requires `--install-python` and leaves system Python untouched.

Upstream `v0.3.4` stays importable and runnable on Python 3.9+ before install so older system Pythons cleanly report `python_too_old` instead of failing at import time, creates an unseeded project `.venv` (Python `3.15` line), installs hash-pinned `requirements-build.txt` and `requirements-runtime.txt` (`--require-hashes`) before installing the project with `--no-deps --no-build-isolation`, hardens the `--` handoff boundary across `_exec` re-entry, and expands diagnostic credential redaction. This package enforces Python 3.12+ via `install/python_bootstrap.py` (`REQUIRED = (3, 12, 0)`).

## Stage flow

1. A sequence ID (such as `MOD1004AA-1`) selects one essay.
2. `essay_stage` reads the stage progress record, validates the request, and returns a draft/Confirm card or saves a confirmed stage.
3. Previews and saves live under `Essay-writer/<module>/versions/<n>/`.
4. Each save requires a matching draft and file fingerprint. Stage 5 is the designed exception: it stores the first draft and advances to stage 6 on preview once its gate passes. The independent review writes the first-draft Word file from the intact saved draft and records the stage 6 pass afterwards, while stage 10 writes the final Word file on confirmation.
5. `essay_health` reports available tools, drafts, and the build marker.

In `stages/stage_run.py`, `_run_stage` dispatches through `_confirm_path`, `_build_stage_body`, `_draft_reply`, and `_save_confirm`, with `_run_card_only` (`minting=True` for next cards, `minting=False` for reopening saved cards) and `_inherited_keep_confirm` invoked directly. `stages/stage_state.py` owns the public stage progress state machine (`Pointer`, `blank_pointer`, `load_pointer`, `commit_pointer`, `record_waiting_card`, `clear_waiting_card`, `advance_pointer`, `revisit_save_pointer`, `grant_room`) and inherited stage 2/3 lock lifecycle (`snapshot_inherited_locks`, `inherited_locks`, `inherited_lock_pending`, `resolve_inherited_lock`), distinct from the on-disk stage save log.

To keep module boundaries clean, `stages/stage_state.py` and `stages/stage_notes.py` never import `stages/stage_run.py` (at load time or inside functions), `stages/stage_notes.py` stays a pure leaf below `stages/stage_state.py`, and `stages/stage_run.py` imports only public `stages/stage_state.py` APIs without re-exporting them.

The 10 stages cover: 1 assignment analysis, 2 thesis/purpose/entries, 3 plan, 4a annotated bibliography, 4b critical review, 5 first draft, 6 re-read and changes, 7 feedback, 8 edit and redraft, 9 references and citations, and 10 final Word output.

## vNext layered foundation (`--vnext`)

Alongside the 10-stage surface, Essay Writer ships a layered 5-phase vNext core arranged as a strict downward DAG (`domain/ <- store/ <- engine/ <- mcp/`):

- **7-tool MCP surface:** `essay-writer --vnext` mounts 6 stateless writer doors (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`) with `<6 KB` startup instructions (`src/essay_writer/prompts/vnext/instructions.md`), while `essay-writer --vnext --reviewer` mounts 1 physically isolated read-only door (`essay_review`). Every tool advertises a JSON Schema `outputSchema` and returns dual `structuredContent` plus plain-English student text, targeting dual-era MCP `2025-11-25` and `2026-07-28` without deprecated `sampling/createMessage` or `roots/list` calls.
- **Cloud-sync-safe single-file SQLite (`sequence.db`):** Each sequence stores its contract, stylometric profile, evidence catalog, claim graph, versioned `ManuscriptIR` revisions, sealed review verdicts, time-unlimited `pending_tx` previews, persisted `word_count_acknowledged` state, and provenance events inside one `sequence.db` file (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, serialized via `workspace/durable.py:file_lock` with short-lived open→commit→close transactions so zero `-wal`/`-shm`/`-journal` sidecars linger in iCloud Drive, OneDrive, or Dropbox). The isolated reviewer seat opens `sequence.db` via `?mode=ro` and `PRAGMA query_only = ON`.
- **Micro Writing Sheet as live Voice Anchor:** Pre-researched writing-sheet point counts scale gently with essay length (`<= 1,500` words → `2` points; `1,501–3,500` → `3` points; `3,501–5,500` → `4` points; `> 5,500` → `5–6` points max). Imported rough bullets or dictated sentences persist as typed `StudentSeedNote`s and blend with any saved voice profile into a consistent live Voice Anchor across both legacy `essay_writing_sheet` and vNext `essay_draft`.
- **Zero-terminal maintenance (`essay_system`):** Health checks, setup, update checks/applies, backup listing/restores, Documents delivery copies, and mode-`0600` privacy-scrubbed support-bundle zips (automatically embedding a redacted `sequence-snapshot.json`) all run directly from plain chat.
- **Deterministic Phase 5 compilation:** Once all 4 unified gate groups pass and the isolated reviewer seals a PASS verdict matching the latest `ManuscriptIR` `ir_sha256`, `engine/compiler.py` deterministically renders `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json` with zero LLM calls.

## Design notes

Stage behaviour in the 10-stage path is prompt-driven: prompts and checklists ship inside `src/essay_writer/prompts/` rather than being fetched at runtime. Tests check observable outcomes (refusals, persisted state, and `.docx` output) alongside thin contract tests pinning chat-contract rules and permanent architectural guardrails in `tests/test_import_graph.py`:

- DAG enforcement with empty `CYCLE_BREAKERS` and `MUTUAL_PAIRS`
- `domain/` pure zero-I/O leaf (`test_domain_package_is_pure_zero_io_leaf`)
- `sqlite3` owned exclusively by `store/sequence_db.py` with `PRAGMA journal_mode = DELETE` (`test_sqlite3_is_owned_by_sequence_db`)
- `store/` strictly below `engine/`, `mcp/`, and `server` (`test_store_does_not_import_engine_or_mcp`)
- `engine/` free of MCP transport and server imports (`test_engine_does_not_import_mcp`)
- `mcp/` thin transport shell free of `sqlite3`, `docx`, `pypdfium2`, and deprecated MCP `2026-07-28` method strings (`test_mcp_layer_is_thin_transport_shell`)
- `fcntl` single-ownership in `workspace/durable.py`, zero cross-module private `_symbol` imports across `src/` and `tools/`, persisted-store single-ownership, `research/resolvers.py` free of `cite_open`/`pypdfium2`, and an exact deferred-import ratchet.

`StageArgs` and `StageContext` keep the 10-stage pipeline typed between MCP handlers and reply writers.

The stage runner and progress record were briefly split into smaller modules and later folded back into the shipping layout above.

## Where to start

- Install and run: `README.md`
- Local Mac setup for Antigravity App: `docs/antigravity-setup.md`
- Operator setup for Grok Bot: `FIRST-RUN.txt`
- Tool contracts: `tools.py` and `docs/workflow.md`
- Public repository history: `HISTORY.md`
