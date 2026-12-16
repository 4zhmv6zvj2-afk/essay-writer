# Architecture

Essay Writer is a model-assisted, confirm-gated academic essay workflow served over MCP. Chat front ends (**Antigravity App** on macOS and **Essay Bot** on Grok Bot) call the 8-tool MCP surface (7 writer tools — 6 essay workflow tools plus standalone `camp_cite` — and 1 isolated reviewer tool), while the package owns the 5-phase state machine, single-file `sequence.db` persistence, opened-PDF verification, deterministic gates, independent review sealing, portable sequence handoff, and Word output.

## Layout

- `src/essay_writer/` — the package.
  - `server.py` — sole MCP & CLI entry point routing bare `essay-writer` (and `--vnext`) to the 7-tool writer stdio server (`run_vnext_writer_stdio`, 6 essay workflow tools plus standalone `camp_cite`) and `essay-writer --reviewer` (and `--vnext --reviewer`) to the 1-tool isolated reviewer stdio server (`run_vnext_reviewer_stdio`, read-only manuscript inspection with verdict-only writes), plus CLI maintenance subcommands (`--version`, `--health`, `--check-update`, `--update`, `--debug-export`, `--debug-tail`, `--support-bundle`, `--read-photo`, `--set-keys`, `--clear-key`, `--test-keys`, and first-run attach flags).
  - `domain/` — pure zero-I/O leaf package (`ir.py`, `stylometry.py`, `manuscript_codec.py`, `source_relevance.py`, `claim_audit.py`, `consistency.py`, `study_quality.py`, `ai_declaration.py`) owning the canonical typed IR (`AssignmentContract`, `StylometricProfile`, `EvidenceCatalog`, `ClaimGraph`, `StudentSeedNote`, `SectionIR`, `ManuscriptIR` with SHA-256 content seal, `GateFinding`, `ClaimSupportNote`, `RevisionTicket`, `ReviewVerdict`, and time-unlimited `PendingAction`), Micro Writing Sheet length scaling (`2`/`3`/`4`/`5–6` points), sliding-window stylometric and anti-template auditing, student-voice anti-inflation checks, source-disagreement spotlighting, claim-to-source excerpt extraction, lazy per-pass `SourceGroundingIndex` (normalized quote matching across margin line numbers, hyphen wraps, edge stripping, and footnote superscripts, plus numeric/token grounding caches), canonical linear-time quote-span scanning and visual/manuscript citation anchor walks (`find_quote_spans`, `collect_visual_anchors`, `collect_manuscript_cited_source_ids`), anti-score detection, two-line verification & qualitative examiner-briefing formatters, and lossless pack/markdown codecs.
  - `store/` — cloud-sync-safe single-file SQLite sequence store (`sequence_db.py`) owning `sequence.db` (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, short-lived open→commit→close transactions under `workspace/durable.py:file_lock`, zero lingering `-wal`/`-shm`/`-journal` sidecars), read-only SQLite access (`?mode=ro` + `PRAGMA query_only = ON`) for the isolated reviewer seat, time-unlimited `pending_tx`, persisted `word_count_acknowledged` and student-stop approvals, atomic backup/restore byte helpers, strictly read-only legacy folder detection (`is_legacy_readonly_folder`), and scrubbed debug snapshots.
  - `engine/` — zero-MCP workflow core (`evidence_verify.py`, `sequence_eval.py`, `fsm.py`, `gates.py`, `reviewer.py`, `compiler.py`, `word_import.py`, `roll_forward.py`):
    - `evidence_verify.py` — disk-verified evidence opening and downloaded-PDF checks reusing `citations/cite_open.py` (refusing missing files, symlinks, path traversal, corrupt PDFs, fabricated quotes, and unprinted pages).
    - `sequence_eval.py` — immutable per-call `SequenceEvaluation` and `evaluate_sequence` (strictly per-call, zero cross-call caching) unifying persisted state loading, verified source opening, and single-pass unified gate execution across FSM, reviewer, compiler, and MCP callers.
    - `fsm.py` — deterministic 5-phase state machine (`INGEST_CONTRACT` → `EVIDENCE_GRAPH` → `MICRO_SHEET_AND_DRAFTING` → `VERIFY_AND_REVISE` → `COMPILE` / `COMPLETE`) accepting an optional precomputed `SequenceEvaluation` in `compute_phase` while reading live approval/verdict/archive/reopen state from `sequence.db`, fresh 1-section context slices (`next_section_slice`), multi-day/post-shutdown resume (`resume_status`), live Voice Anchor blending (`apply_micro_writing_sheet`), and the pluggable `SectionExecutor` protocol (`HostSliceExecutor` default).
    - `gates.py` — unified single-pass 4-group deterministic gate pipeline (citation & source integrity, contract & structure, student-voice anti-inflation, and sliding-window stylometric/anti-template audit).
    - `reviewer.py` — read-only independent review context assembly (`SequenceStore.open_readonly`) and cryptographic `ir_sha256` verdict sealing.
    - `compiler.py` — single-owner pre-approval/pre-compile readiness validator (`verify_ready_for_compile`) and deterministic zero-LLM compiler turning a reviewer-sealed, student-approved `ManuscriptIR` into `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json`, then auto-archiving only that completed version read-only.
    - `word_import.py` — deterministic edited Word (`.docx`) importer via `word/docx_primitives.py` (zero direct `docx` imports in `engine/`) stripping cover metadata and compiled References, preserving section IDs, re-linking unambiguous Harvard citations to `@S#`, and leaving unrecognized citations untouched for Gate 1.
    - `roll_forward.py` — pure Stages 1–4 stage parser (`parse_roll_forward_stage`, refusing Stage 5/Compile/Complete/Archive with `invalid-roll-forward-stage`) and atomic child-version builder (`roll_forward_sequence`) that strips old verdicts, approvals, deliverables, and archive state while leaving frozen parent versions byte-for-byte untouched.
  - `mcp/` — thin dual-era MCP (`2025-11-25` + `2026-07-28`) transport shell (`server_vnext.py`, `schemas.py`, `common.py`, `confirm_mw.py`, `tool_project.py`, `tool_intake.py`, `tool_research.py`, `tool_draft.py`, `tool_compile.py`, `tool_system.py`, `tool_camp_cite.py`, `tool_review.py`) exposing the sole 8-tool surface (bare `essay-writer` 7 writer tools — 6 essay workflow tools plus standalone `camp_cite` — + `essay-writer --reviewer` 1 isolated reviewer tool for read-only manuscript inspection and verdict-only writes) with JSON Schema `outputSchema` + `structuredContent`, plain-English student replies, zero-terminal `essay_system` maintenance, central `pending_tx` and non-mutating roll-forward/module-reopen confirmation middleware (capability-gated `elicitation/create` Form mode with chat fallback), `<6 KB` startup instructions (`prompts/vnext/instructions.md`), and zero deprecated `sampling/createMessage` or `roots/list` calls.
  - `brief/` — assignment brief parsing, contracts, cover specs, mark schemes, Basics-opening rubric summaries (`basics_opening.py`), reflective diary, and photo vision subpackage (`assignment_gate.py`, `basics_opening.py`, `brief_checks.py`, `brief_contract.py`, `brief_io.py`, `cover_spec.py`, `diary.py`, `programme.py`, and `vision.py`), with zero imports from `word/` and pure leaves (`brief_io.py`, `diary.py`, `cover_spec.py`, `brief_contract.py`) sitting strictly below `assignment_gate.py`.
  - `citations/` — Harvard referencing, annotation prose validation, marker parsing, source verification, and opened-source reading subpackage (`annotation_prose.py`, `cite_open.py`, `harvard/`, `not_in_sources.py`, `referencing_guide.py`, `textutil.py`, and `writer_markers.py`):
    - `cite_open.py` — single opened-source and gathered-document reader owning `extract_pdf_pages`, `cached_pdf_text_path`, `read_gathered_text`, and `open_for_citation` over one shared `extracted-text/` sidecar cache and `pdf-read-gaps.json` masking/blank-page pipeline (serialized under `PDFIUM_LOCK` and keyed on `(source, mtime_ns, size, gaps)`).
    - `harvard/` — pure Cite Them Right author-date core (`HarvardCatalog`, `format_reference`, `style_reference_line`, `normalize_author`, `page_value_kind`, and lazy `.docx` projection/verification via `_docx.py`), sharing leaf author primitives from `research/sources.py` with zero `python-docx`, `cite_open`, `saved_sources`, `workspace`, or `word` imports at load time.
    - `writer_markers.py` — single strict 1-based `@S([1-9]\d*)` citation marker parser (`parse_markers`, `check_writer`, plus `has_markers`, `marker_ids`, `mask_markers`) and author-year/reference-line guards.
    - `annotation_prose.py` — annotation and critical-review prose validators shared by `research/research.py` and `word/essay_draft.py`.
    - `not_in_sources.py` — gathered-source intake, lookup reconciliation (delegating personal-author parsing to `research/sources.py`), and claim verification over `cite_open.py`'s public reader interface.
  - `diagnostics/` — diagnostics, health, debug logging, incident logging, unified operator events, redaction core, and sequence backup subpackage (`build_status.py`, `debug_log.py`, `incident.py`, `operator_event.py`, `pack_backup.py`, `redaction.py`, and `vnext_health.py`):
    - `vnext_health.py` — zero-legacy read-only health check (`vnext_essay_health`, `health_read`, `VNEXT_HEALTH_DOORS`) reporting the 8 tools, installed version, active providers, and `sequence.db` projects on disk.
    - `redaction.py` — zero-cycle leaf owning debug flags/paths, secret redaction (`scrub`, `redact_text`, `redact_bytes`, `secret_values`), cover-audit fields, and land/ferry metadata below `vnext_health.py`, `operator_event.py`, and `debug_log.py`.
    - `operator_event.py` — unified closed-record `OperatorEvent` schema, tool/handoff event builders, and private JSONL/text sink.
    - `pack_backup.py` — SHA-256-verified `sequence.db` backup create/list/verify/restore helpers.
  - `install/` — setup, first-run bootstrap, host attach, Mac handoff, and update subpackage (`antigravity_plugin.py`, `first_run.py`, `first_run_host.py`, `first_run_install.py`, `host_env.py`, `mac_handoff.py`, `mac_keys_dialog.py`, `python_bootstrap.py`, `quarantine.py`, `setup.py`, and `update.py`):
    - `antigravity_plugin.py` — zero-terminal Antigravity App plugin writer (`plugin.json`, absolute-path stdio `mcp_config.json`, and `skills/essay-writer/SKILL.md` rendered from `prompts/vnext/antigravity_skill.md` under `~/.gemini/config/plugins/essay-writer`, removing any legacy `rules/AGENTS.md` on re-attach). Emits bare default launch entries (`essay-writer` with `[]` and `essay-reviewer` with `["--reviewer"]`, or `-m essay_writer` / `-m essay_writer --reviewer` via a serving interpreter). Antigravity loads the skill on demand only for essay, report, or reflective diary chats, never coding or unrelated chats.
    - `mac_handoff.py` — Mac Documents handoff (`copy_deliverable_to_mac`, `sequence_mac_deliverables_dir`, quarantine clearing via `quarantine.py`).
    - `mac_keys_dialog.py` — macOS native StandardAdditions dialog helper (`--set-keys`, `--clear-key`, `--test-keys`) that collects optional search credentials privately on-device and stores them in `setup.secrets.json` (`0600`).
  - `research/` — research planning, academic search, source identity, resolvers, search-record persistence, and open-copy download subpackage (`databases.py`, `download_state.py`, `downloads.py`, `min_sources.py`, `papers_to_download.py`, `research.py`, `resolvers.py`, `safe_url.py`, `saved_sources.py`, `search.py`, `search_state.py`, and `sources.py`):
    - `search_state.py` — single owner of `search-results.json` persistence, gather-floor queries, prior PDF lookup rows, and whitespace-safe DOI lookup verification (`verified_doi_lookup_field`).
    - `downloads.py`, `download_state.py` — open-copy PDF downloading and leftover collection behind the `Fetch` port seam, with zero `python-docx` imports anywhere under `research/`.
    - `safe_url.py` — outbound network opener enforcing public http(s) addresses, redirect re-validation, and per-caller byte caps.
    - `sources.py`, `min_sources.py`, `papers_to_download.py` — canonical source identity (`SourceRecord`, `mint_source_id`, `same_source`), gather floors, cited-work counts, and download-set filtering against the saved plan.
  - `word/` — Word document rendering, draft primitives, draft length helpers, and Micro Writing Sheet subpackage (`docx_primitives.py`, `draft_from_review.py`, `draft_length.py`, `essay_draft.py`, `render.py`, and `writing_sheet.py`):
    - `render.py` — pure deterministic `.docx` renderer (`render_word`, `paragraph_segments`) formatting Harvard citations, alphabetical References, cover specs, and tables with zero legacy stage dependencies.
    - `writing_sheet.py` — 1-page Microsoft Word Micro Writing Sheet generator and extractor (`create_writing_sheet_docx`, `read_writing_sheet_docx`, `extract_writing_sheet`) supporting typing or Microsoft Word Dictate, length-scaled point guidance, and Mac deliverable mirroring.
    - `docx_primitives.py` — shared Word formatting, title clamping, safe XML opening, and sequence-ID token rewriting.
  - `workspace/` — workspace paths, durable storage, setup secret store, confirm primitives, vNext project operations, roll-forward, state, voice-profile, and handoff subpackage (`confirm.py`, `durable.py`, `files.py`, `fingerprint.py`, `known_paths.py`, `paths.py`, `roll_forward.py`, `sequence_handoff.py`, `setup_store.py`, `state.py`, `user_place.py`, `vnext_projects.py`, and `voice_profile.py`):
    - `durable.py` — zero-internal-import leaf owning atomic file replacement (`replace_bytes`, `replace_text`, `replace_secret_bytes`, `replace_secret_text`), the sole POSIX `fcntl` cross-process lock primitive (`file_lock`, `try_flock_nonblocking`, `unlock_fd`, `require_fcntl`), JSON helpers (`read_json`, `write_json`), and checkout-write guards (`repo_root`, `RepoSaveRefused`, `refuse_repo_write`).
    - `setup_store.py` — single-owner leaf store for `setup.secrets.json` (`0600` atomic writes, `setup_lock`, `update_setup_secrets`, `read_setup_secret`) and Consensus status predicates.
    - `vnext_projects.py` — direct archive/unarchive, sequence cloning, delete, and unassigned upload helpers backing `essay_project` and `essay_intake`.
    - `confirm.py` — `refuse(..., *, next: str)` requiring an explicit non-empty plain-English `next` sentence on every refusal, plus shared preview/fingerprint helpers.
    - `sequence_handoff.py` — manifest-verified portable zip export and import (`essay_project(action="export" | "import")`) between Antigravity App and Grok Bot.
    - `voice_profile.py` — standalone per-student voice-profile store (`<app_root>/voice-profile.json`), preset and scrubbed sample excerpt extraction, and stylometric baseline loading.
  - `specialists/` — shared chat language and refusal helpers (`grok_bot.py`).
- `tests/` — behaviour tests, E2E stdio & angry-path suites, contract guardrails, and synthetic fixtures.
- `docs/` — operator, setup, writing guides, and Architecture Decision Records (`docs/adr/`).
- `src/essay_writer/_vendor/` — vendored bootstrap core pinned by `VENDOR.json`.

## Package modules

Every product module under `src/essay_writer/` is named here.
`__init__.py` is the package marker and `__main__.py` is the `python -m` entry.
They are not product modules. `brief/`, `citations/`, `diagnostics/`, `domain/`, `engine/`, `install/`, `mcp/`, `research/`, `specialists/`, `store/`, `word/`, and `workspace/` are subpackages, already named in Layout.

- `model_contract.py`
- `prompt_loader.py`
- `runtime_data.py`
- `server.py`
- `student_voice.py`

## Sources

`sources.py` is the single source of truth for a stored work and imports nothing from the rest of the package. `SourceRecord` models each work, `mint_source_id` keeps an existing ID (or valid supplied ID) before minting a new one, and `same_source` matches by ID, locator, canonical DOI, or normalized title/year/author (never title alone, and distinct DOIs stay separate).

`saved_sources.py` reads already-stored file IDs and lookup metadata without minting duplicates. `min_sources.py` enforces the gather floor: a stated source count is that floor, while a silent brief uses eight works per 1,000 words, rounded up, counting distinct works using `sources.py` identity. `papers_to_download.py` computes cited-work bounds and selects the download set that fits the saved plan after works that do not fit the assignment question are dropped.

## Entry points and lockfiles

- **Bootstrap vs. installed setup:** Root `first_run.py` selects or provisions Python before the package can be imported and hands off to `essay_writer.install.first_run`. Inside `src/essay_writer/install/`, `first_run.py` owns CLI parsing and dispatch and delegates to `first_run_install.py` (install/update + Grok Build installer), `first_run_host.py` (Grok Build config attach), `mac_handoff.py` (Mac handoff), and `antigravity_plugin.py` (Antigravity App plugin attach via `--attach-antigravity`), while `host_env.py` holds the shared host probes, `pip_install_command` (`uv pip` fallback for unseeded `.venv`s), and residuals cleanly below them.
- **Portable handoff:** `workspace/sequence_handoff.py` implements `essay_handoff` for sequence export and manifest-verified import between Antigravity App and Grok Bot.
- **Leaf seams:** `brief/cover_spec.py` owns universal cover-page specification, title sanitising, cover-field resolution, residue/identity checks, and page layout; `brief/diary.py` owns reflective-diary signals, entry parsing, and section plans; `word/docx_primitives.py` owns shared Word document formatting, title clamping, and sequence-ID `.docx` token rewriting; `workspace/roll_forward.py` owns `roll-forward.json` persistence; and `research/download_state.py` owns `download-run.json` persistence and canonical saved-PDF matching.
- **Lockfiles:** `uv.lock` is the developer lockfile used by `uv sync`; `requirements-ci.txt` pins CI; `requirements-build.txt` pins build tools; and `requirements-runtime.txt` pins runtime packages for verifiable manual installs.
- **Reproducible releases:** `SOURCE_DATE_EPOCH` comes from the tagged commit, and the release workflow runs two builds requiring identical SHA-256 digests before signing or uploading.

## Vendored bootstrap

The bootstrap core is vendored verbatim from `python-mcp-bootstrap` (`VENDOR.json` pins `v0.3.4`, commit `0fcc374`, and its SHA-256). If `.venv` or the MCP dependency is missing later, rerunning `python first_run.py` re-enters the same bootstrap; downloading Python still requires `--install-python` and leaves system Python untouched.

Upstream `v0.3.4` stays importable and runnable on Python 3.9+ before install so older system Pythons cleanly report `python_too_old` instead of failing at import time, creates an unseeded project `.venv` (Python `3.15` line), installs hash-pinned `requirements-build.txt` and `requirements-runtime.txt` (`--require-hashes`) before installing the project with `--no-deps --no-build-isolation`, hardens the `--` handoff boundary across `_exec` re-entry, and expands diagnostic credential redaction. This package enforces Python 3.12+ via `install/python_bootstrap.py` (`REQUIRED = (3, 12, 0)`).

## Five-phase layered flow

Essay Writer runs a layered 5-phase core arranged as a strict downward DAG (`domain/ <- store/ <- engine/ <- mcp/`):

- **8-tool MCP surface:** Bare `essay-writer` mounts 7 stateless writer tools (6 essay workflow tools — `essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system` — plus standalone `camp_cite`) with `<6 KB` startup instructions (`src/essay_writer/prompts/vnext/instructions.md`), while `essay-writer --reviewer` mounts 1 isolated reviewer tool (`essay_review`, read-only manuscript inspection with verdict-only writes). `--vnext` and `--vnext --reviewer` remain accepted compatibility aliases routing to the same servers. Every tool advertises a JSON Schema `outputSchema` and returns dual `structuredContent` plus plain-English student text, targeting dual-era MCP `2025-11-25` and `2026-07-28` without deprecated `sampling/createMessage` or `roots/list` calls.
- **Single-database persistence & cloud-sync safety (`sequence.db`):** New essays write exclusively to one `sequence.db` file (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, `PRAGMA foreign_keys = ON`, `PRAGMA busy_timeout = 5000`, serialized via `workspace/durable.py:file_lock` with short-lived open→commit→close transactions so zero `-wal`/`-shm`/`-journal` sidecars linger in iCloud Drive, OneDrive, or Dropbox) plus ordinary visible essay files (briefs, PDFs, `writing-sheet.docx`, compiled Word outputs) — never creating legacy `state.json`, `draft.json`, `sources.json`, `tracking/stage.json`, or `.drafts/`. Pre-update legacy folders without `sequence.db` are listed as `Previous version (read-only)` and strictly refused (`legacy-format-readonly`) without modifying any file. The isolated reviewer seat opens `sequence.db` via `?mode=ro` and `PRAGMA query_only = ON`.
- **Micro Writing Sheet as live Voice Anchor:** Pre-researched writing-sheet point counts scale gently with essay length (`<= 1,500` words → `2` points; `1,501–3,500` → `3` points; `3,501–5,500` → `4` points; `> 5,500` → `5–6` points max). Imported rough bullets or dictated sentences persist as typed `StudentSeedNote`s and blend with any saved voice profile into a consistent live Voice Anchor inside `sequence.db`.
- **Zero-terminal maintenance (`essay_system`):** Health checks, setup, update checks/applies (with a plain-English pre-update heads-up to finish older-format essays first), native `sequence.db` backup create/list/restore (SHA-256 verified with `pending_tx` confirmation), Documents delivery copies, and mode-`0600` privacy-scrubbed support-bundle zips (automatically embedding a redacted `sequence-snapshot.json`) all run directly from plain chat.
- **Deterministic Phase 5 compilation:** Once all 4 unified gate groups pass, the isolated reviewer seals a PASS verdict matching the latest `ManuscriptIR` `ir_sha256`, and the student approves the reviewed draft, `engine/compiler.py` deterministically renders `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json` with zero LLM calls.

## Architectural guardrails

Permanent `@pytest.mark.contract` guardrails in `tests/test_import_graph.py` lock the downward layer boundaries:

- DAG enforcement with empty `CYCLE_BREAKERS` and `MUTUAL_PAIRS`
- `domain/` pure zero-I/O leaf (`test_domain_package_is_pure_zero_io_leaf`)
- `sqlite3` owned exclusively by `store/sequence_db.py` with `PRAGMA journal_mode = DELETE` (`test_sqlite3_is_owned_by_sequence_db`)
- `store/` strictly below `engine/`, `mcp/`, and `server` (`test_store_does_not_import_engine_or_mcp`)
- `engine/` free of MCP transport and server imports (`test_engine_does_not_import_mcp`)
- `mcp/` thin transport shell free of `sqlite3`, `docx`, `pypdfium2`, direct `run_unified_gates` imports, and deprecated MCP `2026-07-28` method strings (`test_mcp_layer_is_thin_transport_shell`, `test_mcp_does_not_import_run_unified_gates_directly`)
- Retired 10-stage legacy modules verified deleted and absent from the entire package (`test_vnext_runtime_has_zero_transitive_imports_of_legacy_10_stage_modules`)
- `fcntl` single-ownership in `workspace/durable.py`, zero cross-module private `_symbol` imports across `src/` and `tools/`, persisted-store single-ownership, `research/resolvers.py` free of `cite_open`/`pypdfium2`, and an exact deferred-import ratchet.

## Where to start

- Install and run: `README.md`
- Local Mac setup for Antigravity App: `docs/antigravity-setup.md`
- Operator setup for Grok Bot: `FIRST-RUN.txt`
- Tool contracts & 5-phase flow: `src/essay_writer/mcp/schemas.py`, `src/essay_writer/mcp/server_vnext.py`, and `docs/workflow.md`
- Public repository history: `HISTORY.md`
