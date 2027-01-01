# Changelog

## Unreleased

## 0.28.0 - 2027-01-02

- **Streamlined 2-stop student workflow and atomic plan approval** (PR #926): immediate plain-language Phase 1 brief summary (continuing straight into research unless ambiguous), silent Phase 1 voice check, merged Stop 1 confirmation with Micro Writing Sheet as the recommended default and a 1-click `skip_writing_sheet=true` atomic fast path on `essay_research(action="approve_plan")`, and removal of the redundant post-compile finish popup.
- **Plan-aligned Writing Sheet guide paragraphs and rewrite hints** (PR #923, PR #924): added persisted guide paragraphs (~70–120 words per body section) across SQLite storage, MCP (`save_claim_graph` `section_guides`, `essay_ui_writing_sheet`), Word `writing-sheet.docx`, and the Companion UI Writing Sheet tab with rewrite-in-own-words hints.
- **Full Writing Sheet section goals and headings** (PR #922): removed premature truncation on Writing Sheet headings and goals in the Companion UI.
- **Deterministic Word `.docx` test stability** (PR #925): compared ordered `.docx` archive part digests to prevent 2-second ZIP timestamp flakes.

## 0.27.0 - 2027-01-01

- **Style-driven Word `.docx` layout, brief precedence, locked citation fields, and academic tables** (PR #919): added style-owned `DocumentLayout` defaults (`apa7`: US Letter, 1 in margins, Arial 11pt, 2.0 line spacing, APA 7 heading levels; `harvard_ctr` and `harvard_au`: A4, 2.54 cm margins, Arial 12pt, 1.5 line spacing, tiered left headings) overridden cleanly by explicit assignment brief `page_layout`/`references_layout`, moved body typography into `styles.xml` with zero redundant inline run overrides, locked Word `CITATION` fields (`w:fldLock="true"`), applied `pageBreakBefore` cover latching, switched tables to horizontal academic rules, and fixed footer `PAGE` field rendering.
- **Body inline Markdown, blockquotes, and numbered lists in Word export** (PR #920): added linear-time inline Markdown parsing (`***bold italic***`, `**bold**`, `*italic*`), `>` blockquotes (`0.5 in` indent, no accent bar), and `1.` numbered lists (`List Number`) in `src/essay_writer/word/markdown_runs.py` and `render.py`, with accurate rendered word counts.
- **Quick Look-safe native chart fallback and citation/compartment hardening** (PR #918): wrapped native OOXML charts in `<mc:AlternateContent>` (`mc:Choice Requires="c14"` editable chart + zero-dependency stdlib PNG `<mc:Fallback>`) fixing macOS Quick Look hangs, preserved split CJK Han author names (`王`+`小明` -> `王小明`) across all three Lean wire bridges, stripped redundant leading ASCII `(YYYY) ` on CTR13 `G10.13b` legal citations, and added a downward-only strongly-connected-component ratchet (`15` members / `85` internal edges) in `tools/check_compartments.py`.
- **Pinned `camp-cite-cli` to `v0.6.3`** (`002718fc`, `camp-cite-lean` `v0.6.3` release with verified 4-platform binaries and SHA-256 checksums) and synced referencing/architecture docs and Companion UI bundle.

## 0.26.1 - 2027-01-01

- **Isolated desktop runtime launcher API (`installRuntimeOnly`) and private Python preference** (PRs #911, #912): exported standalone `installRuntimeOnly(options)` in `src/essay_writer/install/dsh_plugin/assets/launcher.mjs` supporting validated `runtimeDirSegments`, `versionDirName`, and `preserveDirNames` with confined private `uv-bin`/`python` installations, and updated launcher Python selection to prefer private `uv` Python 3.12 on supported platforms before falling back to host system Python.
- **Core cold-start, Companion UI refresh, and Lean batching optimizations** (PR #913): eliminated `N + 1` `camp-cite-cli` subprocess calls in `ui_sources_casing.py`/`camp_cite` (batching all sources into one invocation), added lightweight SQLite project summary loading (`SequenceStore.load_project_option_summary()`) with single-owner phase derivation (`derive_phase_from_flags`), added bounded stat-keyed LRU caching (`engine/ui_file_cache.py`) for read-only UI PDF/DOCX checks, and deferred heavy imports across `server.py`, `mcp/__init__.py`, and `mcp/server_vnext.py` so CLI and reviewer cold start avoid loading `pypdfium2`, `python-docx`, and `lxml`.
- **Dependency, lockfile, and test-integrity gates** (PRs #903, #904, #905, #906, #910): upgraded `mcp` to `2.4.1` and `pypdfium2` to `5.16.0` with regenerated lockfiles and a `pyproject.toml`/lockfile drift test, added the static tautological-test gate, removed unused re-exports, and synced Companion UI and engine documentation.

## 0.26.0 - 2026-12-30

- **Pinned `camp-cite-cli` to `v0.6.2`** (`48fe5a2c`, APA 7th trailing delimiter-dot normalization preserving abbreviation periods plus 4 golden regression vectors, `427/427` total) and updated `THIRD_PARTY.md`, `ARCHITECTURE.md`, `README.md`, and referencing docs.
- **PDF verso metadata and corporate author detection** (PR #896): added `pdf_verso_extract.py` and `pdf_preview_sanitize.py`, split `_org_names.py` / `_name_tokens.py` from `camp_cite/names.py`, and hardened corporate author detection with `pdf_verso_and_corporate_authors.json` fixtures.
- **Pinned free registry resolvers** (PR #897): added DataCite, OpenLibrary, arXiv, and PubMed resolvers (`id_resolvers.py`, `id_resolvers_parse.py`) wired into `camp_cite_resolver.py` and `THREAT-MODEL.md` with `registry_resolver_cases.json` fixtures.
- **Cross-style author names and scientific title casing** (PR #898): standardized author name handling and scientific title casing across `camp_cite` (`_coerce_ctr.py`, `_title_casing_structure.py`, `_title_lexicon.py`, `casing.py`, `names.py`, and Lean field/title adapters) with the `name_and_proper_noun_matrix.json` matrix.
- **Messy `.docx` torture corpus and OOXML fixes** (PR #899): added a style-agnostic `.docx` torture corpus (`tests/fixtures/camp_cite/docx_corpus/`) and hardened `_docx_runs.py`, `docx_io.py`, raw checks, and `word_import_narrative.py` for OOXML edge cases.
- **Embedded Zotero/Mendeley CSL-JSON import** (PR #900): added `_docx_csl_json.py` and `_docx_csl_coerce.py` to parse embedded Zotero and Mendeley CSL-JSON fields during Word conversion with digit/`Cf` validation and identity matching (`csl_json_docx_cases.json`).
- **Brief module-code detection and minting on create** (PR #901): extracted `src/essay_writer/mcp/project_create.py` to detect or mint module codes from assignment briefs during `essay_project(action="create")`, returning `module` and `module_source` and updating `contracts/client-responses.json` and MCP schemas.

## 0.25.1 - 2026-12-30

- **Pinned `camp-cite-cli` to `v0.6.1`** (`945e9915`, completing 200/200 *Cite Them Right* Harvard G leaves, 50/50 APA 7th entries, and 33/33 Australian Harvard entries) and updated `THIRD_PARTY.md` and reference docs.
- **Full Core-to-Lean section auto-routing for `camp-cite-lean v0.6.1`**: automatically routes unambiguous source metadata to every verified Lean section across APA 7th (37/37), Australian Harvard (25/25), and *Cite Them Right* Harvard (200/200) and surfaces the exact rule ID through MCP (`camp_cite`) and Desktop provenance lines (`essay_ui_sources_state`) with zero UI dropdown changes.
- **Companion UI cleanup (`ui/sources/`)**: removed all 73 legacy `U+00B7` middle-dot separators across `ui/sources/src/` with a contract test guard (`test_ui_sources_have_no_middle_dots`), bumped row and metadata text from `12px` to `13px`, and disabled Refresh while local manual citation saves are in flight.

## 0.25.0 - 2026-12-30

- **No silent metadata guessing and record-level `source_origin` provenance**: normalized explicit bibliographic placeholder strings (`unknown`, `n/a`, `na`, `tbd`, `none`, `not available`, `not specified`, `[unknown]`, `[missing ...]`, `?`) to absent in `camp_cite` coercion and PDF preview extraction while preserving legitimate author labels such as `Anonymous` and `Anon.`; added lightweight record-level `source_origin` (`crossref`, `openalex`, `pdf`, `user_entered`, `unverified`) across `SourceCard`, `EvidenceRecord` (backward-compatible default `""`), `contracts/camp-cite-schema.json`, and MCP schemas; downgraded standalone `camp_cite(action="generate")` citations carrying `source_origin="unverified"` (or unconfirmed inferred core fields) to `verdict="needs_input"` with an `UNVERIFIED_METADATA` warning and `before_you_submit` note; and enforced hard refusal (`unverified-source-metadata`) on `essay_research(action="save_evidence")` and `essay_research(action="add_pdf")` so unverified guesses cannot enter saved essay sources.
- **Verified Lean 4 citation guardrails across `camp_cite`, `essay_ui_sources_state`, and contracts**: exposed resolved per-source `section_rule_id` (`plan.extra["lean_sections_by_id"]`) across all three Lean 4 style adapters (`harvard_ctr`, `apa7`, `harvard_au`); surfaced additive top-level `verdict` and `diagnostics` plus per-citation `style_id`, `section_rule_id`, `verdict`, `source_origin`, `missing_fields`, and `diagnostics` (including `UNSUPPORTED_SECTION` refusal details, while cleanly refusing `output_docx` writes when refused) on `camp_cite(action="generate")` and `essay_ui_sources_state`; and synced `contracts/client-responses.json`, `contracts/refusals.json`, `docs/refusals.md`, and `tests/snapshots/mcp_schemas.json`.
- **MCP Companion UI citation provenance and inline manual citations (`ui/sources/`)**: replaced the stacked citation metadata pills and callouts with a single quiet provenance line (`.cite-prov`) and one `.attention-item` note (synthesizing missing fields via `Intl.ListFormat`, dropping duplicate missing-field diagnostics, and capping visible lines at 3 with a `{count} more` disclosure); added an inline `<details>` manual-citation entry form for writable `refused` + `UNSUPPORTED_SECTION` sources wired directly to `essay_ui_source_set_manual_citation` with live Unicode code-point counters, read-only guards, inline `Clear` confirmation focusing `Keep`, and mid-flight essay-switch cancellation; added the hollow ochre `Manual / unverified` badge and collapsed row indicator (no `U+00B7` separator) with full `en`, `zh-HK`, and `zh-CN` copy; rebuilt `src/essay_ui/assets/sources.html`; removed the temporary `_OPTIONAL_ADDITIVE_FIXTURE_KEYS` bridge in `tests/test_mcp_ui_sources.py`; and expanded real-browser coverage in `ui/sources/browser_test.mjs`.
- **Double-locked manual citations sidecar, app-only tool, gates, and supervisor comments projection**: added SQLite `meta` sidecar storage for manual citations scoped by `(source_id, style_id)` with `essay_ui_source_set_manual_citation` (`visibility: ["app"]`, enforcing writable/non-archived and Lean `UNSUPPORTED_SECTION` preconditions), batch partitioning for mixed clusters, relink preservation, best-effort reference sorting, Gate 1 blocker/advisory handling, and filtered `activity.tutor_comments` / `tutor_comment_count` projections (`contracts/client-responses.json`, `contracts/refusals.json`, `src/essay_writer/runtime/mcp_schemas.json`).
- **Word `.docx` OOXML fidelity fixes**: stopped `strip_word_labels` from altering Lean bibliography runs, stripped control/BiDi characters, preserved `bib_layout.space_after_pt`, reset inherited `base_rpr` properties and checked empty runs after stripping in `camp_cite/docx_io.py`, and added XML round-trip tests across all three styles plus subprocess and untrusted-input boundary coverage.

## 0.24.0 — 2026-12-30

- **Bounded stateless PDF citation preview (`camp_cite(action="extract_pdf")`)**: added `max_pages` bounding to `extract_pdf_pages` (`pypdfium2` and fallback paths), unified the `50 MiB` (`MAX_UPLOAD_FILE_BYTES`) cap across both `extract_pdf` and `essay_research(action="add_pdf")`, and introduced `src/essay_writer/citations/pdf_cite_extract.py` to validate paths and read local PDFs once via single-fd `read_regular_pdf(..., return_bytes=True)` using at most 3 pages in memory with zero `extracted-text/` or `pdf-read-gaps.json` sidecar writes. Always fences responses with `untrusted: true` and `untrusted_notice`, NFC-normalizes and strips control/`Cf`/BiDi/line-separator characters in `title`/`sanitized_title`, handles scanned PDFs and publisher cover sheets without fabricating metadata, and stays offline by default (`allow_online_lookup=false`).
- **Hardened exact-DOI lookup and honest provenance**: extracted `src/essay_writer/research/doi_lookup.py` enforcing pinned HTTPS URLs (`is_pinned_registry_url`), `5.0`s timeouts, single attempts (`max_attempts=1`), and strict `canonical_doi` equality on `crossref_doi_lookup` (rejecting missing, malformed, or mismatched `DOI` values), plus pinned `5.0`s single-attempt checks on `doi_org_lookup`; updated both standalone `camp_cite` DOI resolution and `extract_pdf` fallback to record `"doi_org"` provenance (never `"crossref"`) when Crossref misses.
- **Confirmed bibliographic fields, `title_casing`, and schema v2 update**: added `"title_casing"` (`{"kind": "text"}`) across `contracts/camp-cite-schema.json` (keeping `schemaVersion: 2`) and every `sourceTypeFields` entry; expanded `essay_research(action="add_pdf")` (via `src/essay_writer/engine/add_pdf_fields.py` and `src/essay_writer/mcp/research_add_pdf.py`) to accept, sanitize, and persist `title_casing` (`"raw"`, `"sentence"`, or `"title"`) and 20 additional confirmed bibliographic fields onto `EvidenceRecord`, rejecting invalid `title_casing` values with `invalid-input`; updated `THREAT-MODEL.md` and rebuilt the Companion UI bundle for `0.24.0`.

## 0.23.0 — 2026-12-29

- **Breaking MCP schema lockdown and strict unknown-field rejection**: removed the 4 remaining legacy top-level aliases (`camp_cite.style`, `essay_review.claim_support_findings`, `essay_draft.other_stage`, and `essay_ui_draft_edit_sentence.expected_version`, making `expected_ir_sha256` required), the 4 dead top-level keys (`essay_project.direct`, `essay_project.confirm`, `essay_compile.word_count_acknowledged`, and `essay_review.word_count_acknowledged`), and incoming nested aliases (`records[].findings`, `rubric_rows[].{score,assessment,comments}`, `craft_findings[].{note,finding,text,comment}`, and `claim_support_notes[].{claim,paper_says,fix}`) while preserving reading of historical persisted SQLite rows, `essay_draft.word_count_acknowledged`, and `essay_system.confirm`; flipped `"additionalProperties": false` on all 8 main tools; added `src/essay_writer/mcp/action_keys.py` to enforce per-action unknown-field rejection (`invalid-input`) across all 8 main tools and runtime input schema validation across all 7 `essay_ui_*` tools while preserving `wire_guards.py` `db_path` precedence and `essay_research({})` -> `open_sources`.
- **MCP tool schema documentation and `approve_draft` optimistic concurrency**: documented 12 previously undeclared live options across `essay_project` (`localPaths`), `essay_intake` (`brief_text`, `tolerance`, `cover_spec`, `layout_justified`), `essay_research` (`question`, `backfill_abstracts`, `source_id`), `essay_draft` (`note`), and `essay_system` (`acknowledge_skipped_searches`, `consensus_plan`, `reason`), plus optional `ir_sha256` on `essay_compile(action="approve_draft")` for optimistic concurrency (reusing `unreviewed-manuscript` on hash mismatch and `invalid-input` on blank/non-string values), with synced `tests/snapshots/mcp_schemas.json`.
- **Tool-door hygiene and `layout_justified` default fix**: aligned `essay_intake(action="save_contract")` default `layout_justified` with `CoverSpec` (`True`), and removed 8 redundant/legacy AI tool-door keys from MCP handlers (`field_values`, top-level `brief_sha256`/`rubric_sha256` on `essay_intake`; caller-supplied `previewFingerprint` on `voice_profile_clear`; `install_grokbuild` forwarding on `essay_system`; and top-level `sources`/`claims`/`reviews` on `essay_research` `summarize`/`critical_review`) while keeping nested contracts, internal preview-to-save forwarding, and Python research helpers intact.

## 0.22.0 — 2026-12-29

- **APA 7th Lean 4 kernel cutover and `camp-cite-cli` `v0.3.2` pin** (PRs #860, #861): added the APA 7th Lean 4 wire bridge behind `Apa7Plugin` (`v0.3.1`), then switched `Apa7Plugin` to run on the verified Lean 4 `camp-cite-cli` `v0.3.2` kernel (`6d9c0b7476c625d744ac3241b9d76b6c34093598`) by default, adding `isOngoing` encoding for open-ended publication year ranges, `camp-cite-cli v0.3.2` ordinal edition support, and an updated `unsupported_platform_message` noting that both `harvard_ctr` and `apa7` require the Lean kernel while `harvard_au` remains available on unsupported platforms.
- **Lean-only `apa7` cleanup and statute locator fix** (PR #862): deleted the legacy Python `apa7` Problem 1 formatting modules (`_format.py`, `_extended.py`, `_authors.py`, `_audit.py`, `_common.py`, `_et_al.py`; `-2,664` net `src/` lines across `344` insertions and `3,008` deletions), relocated surviving helpers into slim `_author_text.py`, `_classify.py`, and `_raw_check.py` modules matching `harvard_ctr`, removed the `backend="python"` switch from `Apa7Plugin`, dropped all 12 legacy `apa7` complexity and file-size ratchets from `tools/check_complexity.py` and `tools/check_file_sizes.py`, preserved `end_value` when normalizing prefixed statute locators (`s. 12–15`, `ss. 13–15`), and updated APA documentation to reflect Lean 4 `camp-cite-cli` `v0.3.2` execution.
- **Decision-audit constant cleanup**: removed the unused `CLAIM_MIN_PASSAGE_CHARS` and `PLAN_MIN_EXCERPT_CHARS` floor constants (the live floors are the `400` passage budget in `CLAIM_SHRINK_BUDGETS` and the `300` excerpt budget in `PLAN_SHRINK_BUDGETS`), pruned narrating comments in `plan_audit.py` (ceiling `591 -> 585`), and updated `docs/verification-methodology.md` to describe those floors without naming the deleted constants. No audit behaviour, version, tag, or release change.

## 0.21.0 — 2026-12-28

- **Pinned `camp-cite-cli` `v0.2.0`, generational suffixes, and CTR 13th toggles**: updated `lean_manifest.json` and docs to `camp-cite-lean` `v0.2.0` (`f59a29963265e0e2fde4e7fb193c7afae79ef655`), wired `Contributor.suffix` (`Jr.`, `Sr.`, `II`, `III`, `IV`) into the Lean wire encoder and initials-first contributor helper, and exposed optional *Cite Them Right* (13th ed.) toggles (`list_all_authors_in_refs`, `strict_accessed_date`, `force_accessed_with_doi`) end-to-end across `HarvardCtrPlugin`, `camp_cite.generate()`, and the standalone `camp_cite` MCP tool (`action="generate"`) with synced schema snapshots.
- **Camp Cite client form schema v2 (`contracts/camp-cite-schema.json`)**: bumped `schemaVersion` from `1` to `2`, added `"boolean"` to `ALLOWED_FIELD_KINDS` in `tools/check_client_contracts.py`, and exposed 11 additional *Cite Them Right* (13th ed.) / `SourceCard` fields (`translated_title`, `collection_title`, `article_number`, `conference_date`, `ctr_section`, `original_language`, `reprint_note`, `medium`, `recipient`, `description`, `in_text_only`) across matching source types while keeping `desktop-compat.json` runtime inputs unchanged.
- **Lean-only `harvard_ctr` cleanup**: removed the legacy Python `harvard_ctr` Problem 1 formatter, backend migration switches (`CAMP_CITE_CTR_BACKEND`), shadow comparison routing, and `tools/compare_ctr_backends.py`; retained slim Problem 2 raw-text checking, saved-line styling, and author helpers under `src/camp_cite/styles/harvard_ctr/`; tightened file-size and complexity ratchets; added `test_lean_docx_audit.py`; and updated docs with Link 1 / Link 2 compliance framing.
- **Roll-forward one-active-version enforcement** (PR #833): enforced a single active version per essay module during roll-forward, updating refusal copy, marker guards, and test coverage across roll-forward flows.
- **Companion MCP UI redesign and editing polish** (PRs #834, #836): adopted Gallery paper and Prussian ink tokens with a unified version picker and vertical progress stepper, calmed Sources, Writing Sheet, and section-level Draft editing with hardened guards and state handling, and removed unused i18n helpers, orphaned string keys, and dead CSS selectors.
- **Canonical cross-platform client contracts and `ui_stage`** (PRs #837, #838, #839, #840): added `contracts/camp-cite-schema.json`, `contracts/client-responses.json` with `tools/check_client_contracts.py` live validation, and `contracts/refusals.json` covering 91 vNext MCP wire `error_code` entries; kept client contracts strictly build-time and CI-only so runtime `desktop-compat.json` stays at 7 `inputs` keys; and added canonical 7-value DB-derived `ui_stage` on `essay_project:resume` and matching contracts.
- **Release verification, testing map, and strict JS/TS dead-code checks** (PRs #830, #831, #832, #835): hardened stripped-PATH wheel smoke checks, live-stdio release probing, and hashed release gates; added a 5-bucket live-stdio E2E suite, UI fixture drift guard, and smart pre-push gates; consolidated the testing map into `docs/testing.md`; and tightened `tsc` dead-code checks for Companion UI and DSH JS.

## 0.20.14 — 2026-12-27

- **Voice profile sample ingestion, store sync, and cleanup** (PRs #827, #828): wired optional `sample_paths` (`.docx`/`.txt`/`.md`) and `source_labels` into `essay_intake(action="voice_profile_save")` (with `src/essay_writer/mcp/intake_voice.py` extracted and `tool_intake.py` ceiling lowered `650 -> 570`), hardened upfront lexical path validation against backslash-rooted, UNC, drive-relative, and Windows forward-slash-rooted paths (dropping `validate_sample_path_raw` off `LEGACY_COMPLEX_FUNCTIONS`), enforced `MAX_PROFILE_BYTES` and explicit profile bounds with `UNTRUSTED_FENCE` on sample excerpts, synced canonical `StylometricProfile` across global `voice-profile.json` and per-sequence `sequence.db` (fixing custom-profile overwrite and adding `SequenceStore.clear_profile()` on `voice_profile_clear`), and retired the unused legacy `_voice_profile_save()` path (`-196` net source lines, dropping another `LEGACY_COMPLEX_FUNCTIONS` entry).
- **Clarity shims, typed baseline metrics, and methodology-drift contract guard** (PRs #826, #828): removed 6 unused `# noqa: F401` re-export shims from `src/essay_writer/domain/stylometry.py` (ceiling `1262 -> 1244`), introduced `StylometricBaselineMetrics(NamedTuple)` for `STANDARD_PROFILE_METRICS` and `LEGACY_STANDARD_METRICS`, removed runtime-unused sections from `src/essay_writer/prompts/reviewer/review.md` (`tests/snapshots/prompts.json` unchanged), clarified the Companion UI `stylometry-` fallback label (`src/essay_ui/activity_text.py`, `ui/sources/src/i18n.ts`, rebuilt `sources.html`), aligned `docs/writing-clarity-calibration-report.md` (`stylometry-uniform-cadence` and `Standard academic (standard)` preset naming) and `ARCHITECTURE.md`, and added a `@pytest.mark.contract` methodology-drift check in `tests/test_docs_truth.py`.

## 0.20.13 — 2026-12-27

- **Plain-first academic clarity default and voice precedence** (PRs #820, #821, #822): recalibrated the default `standard` voice preset (`mean = 17.5` words, `std = 7.0`, lower clause depth and nominalization) with automatic dual-store migration (`voice-profile.json` and `sequence.db`), mode-scoped ceiling rules that keep uploaded student voice samples and Micro Writing Sheet notes untouched, advisory readability gates (`stylometry-clause-overload`, `stylometry-dense-prose-drift`, profile-scaled long-sentence floor `40w`, paragraph cap `225w`, `7.5%` nominalization floor) plus `polish_highlights` in `preview`, a 25-passage cross-discipline calibration suite (`0%` false-positive rate on clean prose), and aligned plain-first drafting and reviewer guidance. Zero changes to `tests/snapshots/mcp_schemas.json` or `contracts/*`.
- **Writing clarity calibration report and methodology sync** (PRs #823, #824): published `docs/writing-clarity-calibration-report.md` and synced active clarity constants and five-tier voice precedence into `docs/verification-methodology.md` and `README.md`.
- **Complexity and docs hygiene** (PRs #818, #819): added downward-only nested-ternary ratchet in `tools/check_complexity.py` and clarified non-blank line counting in file-size docs.

## 0.20.12 — 2026-12-27

- **Runtime launcher hardening** (PR #815): hardened `src/essay_writer/install/dsh_plugin/assets/launcher.mjs` (with matching type declarations in `tools/dsh-types/dsh-bridge.d.ts` and tests in `tests/dsh_launcher.test.mjs`) with Windows 8.3 short-path and `\\?\` drive-letter normalization via `realpathSync.native` and fail-fast UNC/device-path rejection, Rosetta/32-bit/free-threaded Python probing guards plus a single bounded fallback to private `uv` `0.13.7` Python 3.12 (surfacing both errors if the fallback also fails), hardened `checkVenvReady()` checks requiring valid `pyvenv.cfg` and `essay-writer` / `essay-writer.exe` console scripts while permitting standard Linux `umask 0002` inside the `0o700` venv, orphaned `.staging-*`/`.uv-staging-*` cleanup, retention raised to 2 previous unpinned versions plus `preserveDirNames` and `.pinned` baseline protection, and host-neutral bootstrap error messages.
- **Code-line file-size and complexity gates** (PRs #813, #814): updated `tools/check_file_sizes.py` to count non-blank code lines including comments (`450`-line cap, `160,000`-line total circuit breaker) and added downward-only cyclomatic-complexity (`<= 20`) and statement-count (`<= 80`) ratchets in `tools/check_complexity.py`, wired into `tools/run_gates.py`, CI, and docs.
- **Readability blank-line pass** (PR #816): inserted 104 single blank lines between logical blocks across the 10 longest zero-blank functions in `src/` with zero AST or behavior changes (`update.py`, `research.py`, `transactions.py`, `harvard_ctr/_audit.py`, `apa7/_audit.py`, `mac_handoff.py`, `first_run.py`, `writer_markers.py`, `tool_compile.py`, `operator_event.py`).

## 0.20.11 — 2026-12-27

- **Geographic phrase connector and apostrophe matching** (PR #810): updated `camp_cite/proper_nouns.py` so multi-word geographic proper-noun phrase matching normalizes curly apostrophes (`\u2019` to `'`) and applies per-token case rules (`first`, `internal`, `connector`), matching phrases with lowercase connectors and internal capitalization while excluding connector tokens from the protected index set, with regression tests in `tests/camp_cite/test_core_models_and_harvard.py`.
- **Signed `desktop-compat.json` release manifest** (PR #811): added `tools/generate_desktop_compat.py` to generate deterministic `desktop-compat.json` compatibility manifests for non-prerelease tags, wired generation, `SHA256SUMS` inclusion, Sigstore signing/verification, and build provenance attestation into `.github/workflows/release.yml`, updated `.github/workflows/reproduce.yml` and `tools/release_acceptance.py` to rebuild and verify `desktop-compat.json` when present, updated `.github/workflows/ci.yml` shipped-artifacts path triggers and `docs/gates.md`, and added `tests/test_desktop_compat.py` with `tests/fixtures/desktop_compat_golden.json` and updates to `tests/test_release_proof.py`.

## 0.20.10 — 2026-12-27

- **Facade cleanup, locator regex deduplication, and country casing coverage** (PR #808):
  - Removed the test-only monkeypatch proxy (`_SourceRelevanceModule` / `_PATCH_TARGETS`) and 19 private `# noqa: F401` re-export aliases from `domain/source_relevance.py` (`160,653` → `160,627 / 161,000` total `src/` Python lines), keeping all 42 public re-exports intact and updating tests to patch/import from their owning submodules (`passage_extract`, `grounding_index`, `relevance_scoring`, `relevance_models`, `source_page_extract`).
  - Deduplicated identical `_SINGLE_LOCATOR_RE` and `_RANGE_ENDPOINT_RE` in `domain/page_map_lookup.py` into one `_PAGE_LOCATOR_RE` constant.
  - Expanded `camp_cite/proper_nouns.py` (`GEOGRAPHIC_PROPER_NOUNS`: 423 entries; `GEOGRAPHIC_PROPER_NOUN_PHRASES`: 107 entries) to cover UN member states, widely recognized states/territories, and common English demonyms while excluding common-word homonyms `Reunion` and `Guinea` (preserving `Réunion`, `Equatorial Guinea`, `Papua New Guinea`, and `Guinea-Bissau`), with positive and negative-context regression tests.

## 0.20.9 — 2026-12-27

- **Core hotspot modularization** (PRs #800–#805): split the six largest high-churn modules by responsibility into focused `<= 500`-line acyclic modules with zero behavior changes and zero new compartment edges, removing all six from `LEGACY_FILE_CEILINGS` (100 → 94 legacy ceilings; `160,653 / 161,000` total `src/` Python lines):
  - `domain/source_relevance.py` (2,363 → 227 lines) → `relevance_models.py`, `relevance_scoring.py`, `relevance_decisions.py`, `passage_extract.py`, `grounding_index.py`, and `claim_graph_audit.py`.
  - `store/sequence_db.py` (2,338 → 495 lines, remaining sole `sqlite3` owner) → `sequence_db_artifacts.py`, `sequence_db_manuscripts.py`, `sequence_db_reviews_tx.py`, `sequence_db_approvals.py`, and `sequence_db_lifecycle.py`.
  - `decisions/claim_audit.py` (1,989 → 353 lines) → `claim_audit_models.py`, `claim_audit_candidates.py`, `claim_audit_visual_lane.py`, and `claim_audit_text_lane.py`.
  - `workspace/voice_profile.py` (1,587 → 471 lines) → `voice_profile_text.py`, `voice_profile_presets.py`, and `voice_profile_samples.py`.
  - `engine/word_import.py` (1,546 → 325 lines) → `word_import_extract.py`, `word_import_relink.py`, and `word_import_narrative.py`.
  - `domain/manuscript_codec.py` (1,820 → 453 lines) → `manuscript_quotes.py`, `manuscript_citations.py`, and `manuscript_sentences.py`.
- **Architecture & threat-model documentation sync and OOXML import guardrail** (PR #806): synced `ARCHITECTURE.md`, `THREAT-MODEL.md`, and `docs/verification-methodology.md` with all newly split modules, and extended `tests/test_import_graph.py::test_word_import_has_no_raw_ooxml_or_docx_imports` to cover all `engine/word_import*.py` modules.

## 0.20.8 — 2026-12-27

- **Live E2E drafting, grounding, PDF folio, & referencing fixes** (PR #798): kept compiled and saved sections in `contract.required_headings` order regardless of body-first drafting order (`engine/fsm_models.py`, `engine/fsm.py`); wired direct `page_maps_by_source_id` claim grounding across gates, evaluation, free-edit save, and review with a shared `domain/page_map_lookup.py` helper and guarded numeric fallback (`domain/source_relevance.py`, `domain/numeric_grounding.py`, `domain/claim_audit.py`); normalized Unicode degree lookalikes and PDF punctuation-adjacent whitespace in `save_evidence` quote checks (`domain/page_seam.py`); matched Unicode author names during PDF printed-page folio extraction (`citations/pdf_folio_extract.py`); fell back to `source_path`/`doi`/`source_id` when `open_source` omits `locator` (`mcp/tool_research.py`); preserved common geographic proper nouns in sentence-cased titles (`camp_cite/proper_nouns.py`, `camp_cite/casing.py`); tightened `study_quality` unit and `school of ...` affiliation guards (`domain/study_quality.py`); and added bounded Hypothesis Unicode/punctuation property tests (`tests/test_pdf_unicode_property_guards.py`).
- **MCP delete ergonomics & blocking runtime OSV gate** (PRs #796, #797): inferred `module` from canonical `essay_id` in `essay_project(action="delete")` when omitted (`mcp/tool_project.py`), granted `security-events: write` to the runtime OSV job, ran runtime OSV on all PRs into `main` so branch protection can require it without path-filter deadlocks, and documented the time-limited `[[IgnoredVulns]]` waiver policy in `SECURITY.md`.
- **ZIP Unicode collision hardening, lazy engine facade, CI gates, & boundary docs** (PRs #791–#795): rejected canonically equivalent NFC/NFD ZIP entry aliases in `workspace/zip_guard.py` and `workspace/sequence_handoff.py`; made `engine/__init__.py` lazy to cut cold-import overhead; synced `uv.lock` and `requirements-ci.txt`, added Node/TypeScript checks to `tools/run_gates.py --full`, expanded the docs-only CI lane to `pytest -m contract`, and split OSV scanning into blocking runtime vs. advisory dev/UI jobs; hardened the Companion UI compiled-bundle VM test polling; and clarified host-enforced `essay_ui_*` visibility (`N10`) and separate-session reviewer limits (`N9`) across docs and `THREAT-MODEL.md`.

## 0.20.7 — 2026-12-26

- **Maintainability & code consolidation** (PRs #785–#788): simplified core modules across four consolidation passes (`-6,143` net `src/` Python lines, bringing 9 oversized modules under 500 lines and lowering `MAX_TOTAL_SRC_LINES` from `166,500` to `161,000`) with zero behavior loss — moved static MCP popup copy and tool schema definitions into packaged `runtime/popup_copy.json` and `runtime/mcp_schemas.json`, and consolidated shared helpers across referencing styles (`camp_cite`), MCP tool dispatch/envelopes, research HTTP/candidate/storage modules, `sequence_db` CRUD/metadata operations, `engine` UI/gate helpers, `essay_ui` view models, `brief` parsers, `domain/text_norm`, and `decisions/audit_common`.
- **Installer archive & project-root validation** (PR #788): tightened TAR extraction in `install/update.py` with symlink-ancestor, per-member link, and `O_NOFOLLOW` write guards, and hardened project-root discovery with direct-child link checks and strict `tomllib` parsing.
- **Referencing parity & UTF-8 recovery** (PRs #786, #787): restored Cite Them Right Harvard Unicode numeric edition matching (for example, `"٢"` → `"2nd edn."`) while keeping APA 7th and UNSW Harvard ASCII-only, and added safe corrupt-UTF-8 recovery in `download_state.py`.
- **Documentation sync** (PR #789): synchronized `ARCHITECTURE.md`, `THREAT-MODEL.md`, `SECURITY.md`, `AGENTS.md`, `docs/gates.md`, and `docs/verification-methodology.md` with the refactored module layout and security controls.

## 0.20.6 — 2026-12-26

- **Store, compiler archival, & MCP transaction durability** (PRs #776, #777): preserved live SQLite rollback journals on failed backup replacement; made compile-and-archive sealing atomic with `evidence-map.html` and `before_commit` `provenance.json`; aligned `REVISE` verdict invalidation, contract/evidence compile-seal clearing, pre-draft `pending_tx` pruning, and single-owned `workspace/chat_fallback.py` cleanup with the protocol; added DELETE-mode lingering zero-byte/orphan sidecar cleanup, read-only sidecar-race snapshot retries, and secret-file parent-directory `fsync`; bound roll-forward `child_num` with atomic claims; enforced Stop 1 plan-approval and `plan_sha256` binding on `writing_sheet_skip`; moved to consume-before-confirm with transient-error recovery and live-tx fallback preservation; and added dead-PID/expired `.claimed-*` sweeping and version-level `archived.json` detection.
- **Word round-trip, OOXML extraction, voice sampling, & writing-sheet sanitization** (PRs #768, #772, #779): preserved edited parenthetical, narrative, and secondary Word `CITATION` fields; expanded cover-block detection for dotted/long titles, cover metadata tables, and inline page breaks; added caseless-script (CJK/Arabic/Hebrew/Thai) author relinking; balanced complex-field depth across `<w:del>`/`<w:moveFrom>`, extracted `<w:dir>`/`<w:bdo>`/`<w:rubyBase>`, unified `<w:sdt>` body/table traversal across all extractors, and enforced a shared `MAX_DOCX_TABLE_CELLS` budget; prevented `voice_profile` from discarding narrative-citation body paragraphs; eliminated quadratic CPU DoS loops, stripped all Unicode `Cf`/`U+180E` format characters and ANSI/BiDi controls with bounded ANSI stripping, and guarded bare module IDs on archived versions.
- **PDF extraction, quote grounding, numeric ranges, candidate deduplication, & `camp_cite`** (PRs #778, #780, #783): added linear-time KMP quote boundary matching and bounded linear-time candidate deduplication (`_TitleDedupIndex`); preserved repeated edge-line negations/prose while filtering rotated vertical margin watermarks; preserved TeX backtick quotes and clitic acute apostrophes; expanded academic negation cues, propositional colon scope, numeric `no.` issue guards, and linear-time question-polarity checks; added ligature, soft-hyphen, Latin diacritic, CJK, numeric range, and Unicode/percent/page-seam footnote support; and fixed `camp_cite` multi-author disambiguated narrative initial parsing across `harvard_ctr`, `apa7`, and `harvard_au`.
- **Redaction, Windows NTFS-junction confinement, & verification suites** (PRs #767, #769–#771, #773–#775, #781, #782): compiled stored-secret redaction regex once per MCP response/snapshot and required `stored_pattern`; migrated all 138 bare `.is_symlink()` calls across non-vendor `src/` to junction-safe `is_link()` backed by an AST contract guard; added a formal TLA+ workflow blueprint and BFS checker (`workflow_protocol.tla`), stateful MCP chaos suite, security/sanitizer parity matrix, `v0.20.5` upgrade-compatibility fixtures, offline quality scorecard, multi-style `camp_cite` Hypothesis tests, real-browser Companion UI CI checks (with gated browser `--no-sandbox`), parallelized release pytest/gates, and CPU-time `time.process_time()` test enforcement.

## 0.20.5 — 2026-12-26

- **Security hardening across SQLite, filesystem confinement, MCP, research, Decision AI, & Companion UI** (PRs #742–#752, #757–#761): SQLite restore sanitization, schema allowlisting & single-pass linear DDL lexer, cross-platform deliverable path confinement (`is_windows_drive_prefix` + `validate_windows_safe_segment`), control-file & `0600` `papers.zip` confinement, Stop 3 writing-sheet gating & MCP elicitation/fail-closed archive guards, pre-confinement lexical guards, APFS case-folding & Windows extended-length/handle-based NTFS ACL/junction hardening (`win32_set_dir_dacl`, `is_link()`, `os.name == "nt"`-safe `is_world_writable_dir`), single-fd bounded upload/PDF/sequence readers (`upload_io.py`), decision model sentinel integrity, cache/provider/fallback hardening, shrink-only network read deadlines (`safe_url_read.py`), OpenAlex/BiDi/Unicode `Cf` scrubbing, draft marker re-attachment & untrusted fence neutralization, and MCP `warnings`/mapping-key/non-primitive/nested macOS chat-path redaction.
- **Architecture, security policy, & threat model docs sync** (PRs #762, #764): synced `THREAT-MODEL.md`, `ARCHITECTURE.md`, and `SECURITY.md` with all 32 newly extracted `src/` modules, `windows_acl.py` / `harden_private_dir` handle-based NTFS DACLs, exact `ctypes`/`fcntl`/`msvcrt`/`winreg` guardrails, and the structured machine-path keys vs. scrubbed student prose/warnings boundary; surfaced the minimal-comments rule (`CODING_STANDARDS.md` §5) in `AGENTS.md`.
- **Dependencies, cleanup, & CI stability** (PRs #727, #728, #753–#756, #763, #764): bumped GitHub Actions (`osv-scanner.yml`, `scorecard.yml`) and 9 Python dependencies (`pyproject.toml`, `requirements-ci.txt`, `uv.lock`); removed unused test fixtures, audit-cache aliases, dead install re-exports, and unused citation regexes; encoded `OAuthCacheKey` / `_CachedAccessToken` as typed `NamedTuple`s, extracted `_advance_bracket_depths_clamped`, and pruned narration comments (lowering `paths.py` → `1225`, `durable.py` → `875`); and switched CJK linear-time test checks to `time.process_time()` with `2.0s` bounds to prevent Windows CI preemption flakes.
- **CI rebalance & Windows CI guards** (PR #765): split CI static checks into a parallel `Static checks` job, moved PEP 669 branch coverage reporting to the Ubuntu Python 3.15 cell, expanded Windows CI to 4 shards, added Windows path and platform contract test guards (`tests/test_windows_ci_guards.py`), and stabilized passage-extraction linear-time checks in `tests/test_source_relevance.py` using `time.process_time()`.

## 0.20.4 — 2026-12-25

- **Companion UI interaction, accessibility, locale, & narrow-layout fixes** (PR #739): dismissed open, pinned, hovered, or focus-within `Check claim` proof popovers on `Escape` while keeping `aria-expanded` in sync; added an inline `Skip` confirmation strip (`Confirm skip` / `Cancel`, `Escape` focus restore, and automatic resets across navigation and save actions) to the Writing Sheet; cleared tab-scoped `.notice-bar` notices on tab switch (preserving active Trash popup notices); switched the Writing Sheet save button label to localized `Save Notes` when chat handoff is unavailable; toggled Decision check `<details>` `<summary>` labels between localized `Show` and `Hide`; normalized stray spacing before punctuation in inline Draft sentence accessible names with native `Enter`/`Space` (`keyup`) keyboard semantics and expanded wrapped sentence hit targets; applied host `ctx.locale` prior to initial payload hydration and clarified Chinese Writing Sheet word counts (`字詞` / `字词`); added a container-aware narrow (`<= 560px`) vertical workflow stepper (with `@supports not` `@media` fallback) and increased dark-mode review-loop arc contrast without overriding tone strokes; enabled cited/noted archived Draft sentences to open the read-only drawer even when `citation_summary` is omitted; and replaced fixed 30ms sleeps with deterministic `waitFor` polling in the compiled-bundle test.
- **Narrow Draft `Ask AI` layout, inline citation click target, & empty-notes Save polish** (PR #740): made `.draft-drawer` a size container with `@container (max-width: 520px)` (and `@supports not` `@media` fallback) so the Draft `Ask AI` input spans full width above the scope selector and send button in narrow panes while keeping wider single-row layouts unchanged; added `pointer-events: none` on `.draft-sent-inline .draft-cite-inline` so clicks over inline citations target the interactive sentence wrapper cleanly; and re-rendered Writing Sheet when empty-notes `Save` runs while `#ws-skip-confirm` is open so the confirmation strip closes immediately and `Skip` `aria-expanded` syncs to `"false"`.

## 0.20.3 — 2026-12-25

- **SQLite concurrent sidecar read-race fix** (PR #731): retried read-only opens on vanishing SQLite sidecars and guarded `is_link()` sidecar presence checks against `FileNotFoundError` in `store/sequence_db_recovery.py` while preserving fail-closed symlink/junction refusal, corruption errors, and archive immutability.
- **Research, Decisions, & MCP Wave 2 modularization & hardening** (PRs #729, #730, #732–#735): consolidated OpenAlex parsing (`research/openalex_parse.py`) and extracted bounded concurrent abstract backfill (`research/abstract_backfill.py`); extracted citation snowballing (`research/snowball.py`, `research/snowball_rank.py`), typed `ResearchProviders` / `DecisionRerankerFn` seams, sanitized OpenAlex fields before scrubbing, and bounded snowball fetches; encapsulated audit cache I/O behind `decisions/cache_io.py` with ancestor symlink/junction, FIFO, int-limit, and dangling `archived.json` checks plus disk-first `find_plan_verdicts_for_graph`; split read-only provenance summarization (`decisions/provenance_summary.py`) from `decisions/provenance_store.py` and deduplicated the write-lock pipeline; extracted dual-era Form Elicitation & MRTR protocol handling into `mcp/elicitation.py` with English/partial-prefix popup field sanitization and non-string `action` guards; extracted `mcp/tx_snapshots.py` and unified pending-transaction lifecycles (`confirm_mw.py`, `transactions.py`); and removed three grandfathered Ruff waivers in `pyproject.toml`.
- **Documentation, standards, & repo cleanup** (PRs #726, #736, #737, plus pre-release docs sweep): restructured `README.md` and synced repo-wide docs, prompts, and configs with `v0.20.2`; synced `ARCHITECTURE.md`, `THREAT-MODEL.md`, `docs/verification-methodology.md`, `docs/model-contract.md`, `docs/operator-log.md`, and `docs/testing.md` with Wave 2 modules and seams; added the anti-golfing rule to `CODING_STANDARDS.md`; and removed stale `FRIEND-PROMPT.txt` entries from `.gitignore`.

## 0.20.2 — 2026-12-24

- **OpenRouter free-tier rate-limit handling & live quota probe** (PR #717): added `src/decision_model/openrouter_limits.py` and updated `openrouter_catalog.py`, `providers.py`, `runtime.py`, `types.py`, `decisions/adapter.py`, and `install/mac_keys_dialog.py` to latch exhausted free pools until `X-RateLimit-Reset` when `X-RateLimit-Remaining: 0`, cap transient `:free` 429/529 hops with `Retry-After`-aware backoff, surface `free_quota_exhausted` outcomes, and show live remaining free requests during `/api/v1/key` checks.
- **Canonical engine, diagnostics, Companion UI, ZIP, & PDF I/O seams** (PRs #718–#722): unified persisted `sequence.db` snapshot loading (`SequenceSnapshot` / `load_sequence_snapshot`) and pure 5-phase / draft-status derivation in `engine/sequence_eval.py` and `engine/fsm_models.py` (`<= 1` SQLite connection per hot-path call); consolidated private `0o600` rotating log writes, reads, and wipes into `diagnostics/log_io.py` with uniform `O_NOFOLLOW`/`O_CLOEXEC`, `S_ISREG`, `harden_private_fd`, `refuse_repo_write`, and symlink/NTFS junction ancestor checks; promoted `SequenceStore.readonly_snapshot()` and consolidated Companion UI sequence access, Unicode `Cf`/bidi hygiene, NTFS junction confinement, and MCP adapters into `engine/ui_access.py` and `mcp/tool_ui_common.py`; extracted the policy-driven bounded ZIP archive guard (`workspace/zip_guard.py`) across `word/docx_ooxml.py`, `workspace/sequence_handoff.py`, and `install/first_run_install.py`; and introduced `citations/pdf_io.py` for single-fd confined PDF reads alongside single-pass `OpenedPaper` page-map projections.
- **Architecture & threat-model docs sync** (PR #723): synced `ARCHITECTURE.md` and `THREAT-MODEL.md` with the new canonical modules and security enforcement seams from PRs #718–#722 and removed stale helper references.

## 0.20.1 — 2026-12-24

- **Core architecture modularization, dead-code pruning, & static quality ratchets** (PRs #663–#691, #693, #695, #696, #698–#700, #707, #709, #712): extracted cohesive leaf modules across `camp_cite`, `citations`, `decisions`, `domain`, `engine`, `research`, `store`, `word`, and the Companion UI (`ui/sources/src/main.ts`); deduplicated shared validation, install, incident, citation-style, and UI helpers; pruned unused legacy symbols and stale allowlist entries; and added stdlib-only file-size (`tools/check_file_sizes.py`, with a `165,000`-line `src/` circuit breaker), normalized-AST duplicate (`tools/check_duplicates.py`), and dead-code (`tools/check_dead_code.py`) ratchets wired into `tools/run_gates.py` and CI.
- **OOXML, ZIP, symlink/junction, & input hardening** (PRs #705, #706, #708, #714, #715): rejected mismatched or backslash-containing ZIP entry names using `orig_filename` across Word/DOCX, sequence handoff, and first-run installer readers; added explicit 64-level recursion depth bounds to all recursive OOXML XML walkers; replaced `.is_symlink()` with cross-platform `is_link()` (catching Windows junctions) across workspace, citations, and diagnostics path checks; enforced deterministic secret-redaction ordering and bounded log reading (`diagnostics/log_io.py`, documented in `THREAT-MODEL.md`); added cross-process cache locking for `page_image`; and hardened research timeout/JSON recursion/overflow handling (`safe_url.py`, `resolvers.py`), empty-issues refusal guards, and tutor comment sanitization.
- **OpenRouter decision-model reliability & shared cross-platform contracts** (PRs #692, #697, #703, #704, #710): fetched the live OpenRouter decision-model catalog upfront with automatic fallback to the next model on HTTP 422, added the opt-in `ESSAY_WRITER_IGNORE_SETUP_SECRETS` switch, and added canonical shared contracts (`contracts/openrouter-policy.json`, `contracts/i18n-shared.json`, `contracts/security-vectors.json`) shipped via `MANIFEST.in` alongside the free-only policy flag.
- **Hot-path performance & CI/test harness efficiency** (PRs #711, #713, #715): eliminated redundant path resolutions (`known_paths`), reused read-only SQLite snapshots across multi-step reads (`sequence_store`), cached normalized terms in source relevance matching, rebalanced Windows CI test shards with longest-processing-time (LPT) scheduling (generalized for arbitrary shard counts), and cached the test tool loader.

## 0.20.0 — 2026-12-23

- **Private local HTML evidence map on compile** (PR #650): added a zero-I/O, zero-JS static HTML evidence map renderer (`src/essay_ui/evidence_map.py`) exported on compile with strict CSP, HTML/attribute escaping, BiDi/control stripping, and relative-only local PDF links (`engine/compiler.py`, `mcp/tool_compile.py`).
- **Verified PDF page maps & compiled AI-use declarations in Companion UI** (PR #651): projected verified physical-to-printed PDF page maps and compiled AI-use declarations in the Companion UI (`essay_ui/sources_model.py`, `essay_ui/draft_model.py`, `engine/ui_sources.py`, `engine/ui_draft.py`, `citations/cite_open.py`) and deduplicated/cached read-only PDF page index lookups (`engine/evidence_verify.py`).
- **App-only free-edit section save tool (`essay_ui_draft_save_section`)** (PR #652): added the sixth app-only Companion UI tool (`engine/ui_draft_free_edit.py`, `mcp/tool_ui_draft.py`, `mcp/schemas.py`, `mcp/server_vnext.py`, and DSH allowlist in `host.mjs`/`client.cjs`) preserving locked headings and visuals while enforcing deterministic Gate 1 citation/source/quote integrity, embedded-heading and NFKC marker checks, and `expected_ir_sha256` optimistic concurrency.
- **Atomic mid-draft PDF source ingest (`essay_research(action="add_pdf")`) & stale evidence-map cleanup on roll-forward** (PR #653): added `engine/add_pdf.py` and `store/evidence_merge.py` for atomic mid-draft PDF verification and append during Phases 2–4 without disturbing existing `S1..SN` records or Stop 1 approval (invalidating stale Phase 4 seals and draft approvals), hardened metadata, symlink, mixed-slash UNC, and Win32 device-path guards (`workspace/paths.py`), and excluded stale evidence maps on roll-forward (`engine/roll_forward.py`).
- **Offloaded blocking MCP tool handlers & scrubbed MCP progress notifications** (PR #654): added `domain/progress.py` and `mcp/progress.py` to offload blocking MCP tool handlers onto worker threads via `anyio.to_thread` and emit scrubbed `notifications/progress` updates across PDF ingest, compile, evidence verification, downloads, and search.
- **OpenRouter Decision AI BYOK alignment, dynamic free-model discovery, & credit gate** (PR #656): added `src/decision_model/openrouter_catalog.py` with dynamic free-model discovery, credit gating, hardened catalog JSON and `Decimal` pricing checks, and updated `runtime.py` / `types.py` / `providers.py` / `decisions/adapter.py` BYOK policy handling.
- **Companion UI unified `1040px` shell width & static DOM ID invariant guard** (PRs #658, #659): unified Companion UI shell width to `1040px` across all tabs (`ui/sources/src/styles.css`, `main.ts`, `docs/ui-style.md`), removed unused static `id` attributes (`ui/sources/src/index.html`, rebuilt `src/essay_ui/assets/sources.html`), and added an `HTMLParser`-based static DOM ID invariant guard (`tests/test_essay_ui_sources.py`).
- **DeepSeek Harness student-facing plugin copy, verified Desktop install flow, & root catalog manifest** (PRs #660, #661): switched DSH `locale/en.json` to `DSH_PLUGIN_DESCRIPTION`, rewrote generated plugin `README.md` for students (explaining all 3 components and 4 sidebar tabs with zero internal plumbing), updated `README.md` and `docs/dsh-setup.md` with verified Desktop install steps, and added a drift-proof root `package.json` manifest guarded by `tools/check_release_version.py` and `MANIFEST.in`.
- **Documentation & onboarding sync** (PRs #655, #657): unified the Antigravity App Quick Start prompt across OSes (`README.md`, `docs/antigravity-setup.md`), documented pinned downstream contract files in `AGENTS.md`, and synced docs for all 6 app-only Companion UI tools, Cantonese (`yue`), DSH launcher platform limits, Grok Bot vs. Grok Build wording, gather floor, `SEP-1865`/`MRTR` expansions, Windows tooling/handoff, `requirements-build.txt`, and CLI `support_bundle` `sequence-snapshot.json` parity.

## 0.19.4 — 2026-12-23

- **PyPI script alias & publish verification** (PR #645): added the `essay-writer-mcp` console script alias and hardened PyPI archive and entry-point publish verification.
- **PDF grounding two-column & soft-hyphen fixes** (PR #644): peeled split edge headers/footers and normalized soft-hyphen sentinels in PDF grounding (`pdf_grounding_helpers.py`, `manuscript_codec.py`, `cite_open.py`).
- **Acyclic module splits & guardrails** (PRs #643, #646): split `dsh_plugin/__init__.py` (1,547 lines → 6 acyclic modules) and `cite_open.py` (4,759 lines → 10 acyclic modules) with zero behavior changes, keeping every function under 100 lines and tightening compartment, import-graph, `ctypes`, and non-`pypdfium2` leaf guardrails.
- **Docs, comment cleanup, & symmetry** (PR #647): synced `ARCHITECTURE.md`, `THREAT-MODEL.md`, `docs/refusals.md`, stale docstrings, and test labels; enforced minimal comments across all 16 refactored modules; removed `# type: ignore[arg-type]` in `dsh_plugin/market.py`; and added explicit `refuse_repo_write` symmetry in `pdf_cache.py`.
- **Citations & DSH edge-case fixes and hardening** (PR #648): fixed dynamic `chop_pdf` limit wording, targeted ACM download-banner matching (allowing `"download"` in titles), word-boundary `_PROFILE_LOCK_RE` (adding Win32/POSIX/SQLite lock errors without false positives), and YAML 1.2 comment stripping in `dsh_reviewer_enabled`; added shared `read_regular_pdf_bytes` (`O_NOFOLLOW`/`O_BINARY`/`O_NONBLOCK`/`O_CLOEXEC` + `fstat` + truncation check), `chop_pdf` and `read_confined_pdf_bytes` ancestor symlink checks, delimiter-checked `/Encrypt` + stream-stripped pre-checks before PDFium, bounded uncompressed stream budget accounting, and Windows `ComSpec` absolute/non-symlink `cmd.exe` validation; removed unused `which` parameter from `dsh_plugin/bundle.py` helpers.
- **Availability docs** (PR #642): updated PyPI and Official MCP Registry availability notes in docs after `v0.19.3`.

## 0.19.3 — 2026-12-23

- **Apache 2.0 relicensing** (PR #636): switched the repository license from `AGPL-3.0-only` to `Apache-2.0` (`LICENSE`, `pyproject.toml`, `README.md`, DSH plugin metadata, and license/author/plugin tests). The `python-mcp-bootstrap` MIT attribution and historical changelog entries remain unchanged.
- **PyPI, Official MCP Registry, and Glama publishing setup** (PRs #637, #638, #640): added `server.json` (Official MCP Registry schema `2025-12-11` for `io.github.4zhmv6zvj2-afk/essay-writer`), `glama.json` (maintainer `4zhmv6zvj2-afk`), the `mcp-name` ownership marker in `README.md`, and gated OIDC post-publish workflows (`.github/workflows/publish-pypi.yml` for `essay-writer-mcp` with cosign/attestation re-verification and `.github/workflows/publish-mcp-registry.yml` with pinned SHA-256 `mcp-publisher` `v1.8.41` verification and strict Python extraction). Updated `SECURITY.md` to document both release pipelines and tightened `tests/test_publish_channels.py`.
- **Expanded release version guard** (PR #639): extended `tools/check_release_version.py` to fail closed on mismatches or missing version fields across `src/essay_writer/__init__.py`, `server.json`, `ui/sources/package.json`, `ui/sources/package-lock.json`, and `ui/sources/src/main.ts` when present, while keeping legacy minimal trees passing.
- **Cleanup**: updated the synthetic `fake_license` fixture in `tests/test_dsh_plugin.py` to Apache License 2.0 text for consistency.

## 0.19.2 — 2026-12-22

- **Human-only Move to Trash for archived essays** (PRs #631, #633): added the fifth app-only Companion UI tool (`essay_ui_delete_archived`) and a **Move to Trash** button on archived essays in the Companion UI (`ui/sources/`, rebuilt `src/essay_ui/assets/sources.html`, and DSH sidebar bridge); requires an out-of-band native OS confirmation popup (with safe Cancel focus) and moves archived essay folders to the system Trash/Recycle Bin rather than permanently deleting them, with Windows trash checks, scope guards, and updated refusals/docs.
- **PDF quote grounding & cross-page seam matching** (PR #632): hardened PDF quote normalization and cross-page seam matching across `manuscript_codec.py`, `pdf_grounding_helpers.py`, `cite_open.py`, and `source_relevance.py`, including running-header guards, page-range contiguity bounds aligned with `_parse_page_targets`, hard and Unicode hyphen-wrap guards after negation cues, and DoS bounds.
- **Grok Build Desktop & CLI support** (PRs #627, #630): updated `--attach-mcp` to configure Grok Build Desktop (`~/.cursor/mcp.json` when `~/.cursor` exists) alongside `~/.grok/config.toml` and launch via an absolute Python `-P` path; documented verified Grok Build Desktop and CLI setup in `README.md`.
- **Canonical body word counts, advisory labels, & archived-delete hint** (PR #626): unified rendered body word counts across the engine, Word renderer, and Companion UI; labelled advisory checks clearly in the UI and gates; and included the folder path on archived-delete responses.
- **Research summarize & source resolution fixes** (PR #628): updated `summarize` to use the contract essay question and resolved saved source IDs and DOIs cleanly in `open_source`.
- **Sample Word output screenshot & docs sync** (PR #634): added `docs/images/word-output-sample.png` to `README.md` and updated the app-only Companion UI tool count from 4 to 5 across `GLOSSARY.md`, `SECURITY.md`, and `docs/testing.md`.

## 0.19.1 — 2026-12-22

- **DeepSeek Harness (`dsh`) plugin description & npm publish reliability** (PRs #622, #624): updated the shared DeepSeek Harness plugin description (`DSH_PLUGIN_DESCRIPTION`) to a concise 149-character summary that fits community Discover listings without truncation across local bundles, npm `package.json`, and `dsh-market-index.json`; extended the post-publish npm registry visibility poll in `publish-dsh-npm.yml` from 2 minutes to 5 minutes so `dsh-discover` updates complete cleanly on slower npm propagation.
- **Dead-code & documentation cleanup** (PRs #614, #621, #623): removed verified unused symbols across `camp_cite`, `citations`, `research`, `word`, `workspace`, core engine modules, `tools/release_acceptance.py`, and test helpers; updated `docs/testing.md` for Windows CI, broadened dead-code cleanup standards, and refreshed stale diagnostics docstrings.

## 0.19.0 — 2026-12-22

- **Native Windows 10/11 support** (PRs #597, #598, #599, #602, #604, #605): Win32 `LockFileEx` locking, handle-based protected NTFS DACLs (`ReOpenFile(WRITE_DAC)` + `SetSecurityInfo`), NTFS-safe source filenames, Windows path/junction/UNC guards and redaction, native PowerShell 5.1 WinForms `--set-keys` dialog (`keys_dialog_win.py`), OneDrive-aware `Documents\Essay Bot` redirection via `SHGetKnownFolderPath`, `python.exe -P -m essay_writer` Antigravity launch, Windows CI test suite, and Windows docs/classifier.
- **DeepSeek Harness (`dsh`) 4-tab Companion Sidebar & 1-Click npm / Discover Distribution** (PRs #600, #601, #603, #606, #607, #608, #609, #610): self-contained right-sidebar SEP-1865 bridge (`host.mjs` + `client.cjs`) with desktop `.pdf`/`.docx` file opening, live React/Cordis bridge fixes, 12-file zero-dep `dsh-essay-writer` npm package with `lib/launcher.mjs` (SHA-256 verified wheel download, macOS Hardened Runtime `codesign` check, hash-pinned `uv` `0.13.7` zero-Python fallback, `is_dsh_managed_runtime` update protection), DSH Discover Format 1 index (`dsh-market-index.json`), and GitHub Actions npm OIDC Trusted Publishing workflow (`publish-dsh-npm.yml`).
- **Open-Access PDF download reliability & diagnostics** (PR #617): versioned `USER_AGENT` + PDF `Accept` header, bounded `429`/`5xx` retries, `MAX_REDIRECTS=6` with one-way `http -> https` upgrades while keeping `https -> http` and private-IP blocks, opt-in bounded ephemeral per-request cookie jar (`strict_domain=True`, `<= 16` cookies / `<= 4096` bytes), `research/oa_links.py` (`citation_pdf_url` & alternate PDF link single-hop follow-up plus ranked OpenAlex/Unpaywall OA mirrors), `bot-blocked` `403` classification, scrubbed failure reasons, and per-URL retry stop isolation.
- **Deterministic architecture, workflow, & CI safety guards** (PRs #611, #612, #615): zero-dep compartment boundary linter (`tools/check_compartments.py`) with 3-way host plugin quarantine, atomic-write single-owner guard, and orphan-module detection; fixed-seed 350-transition 5-phase workflow state-machine invariant suite (`tests/test_fsm_state_machine_invariants.py`); MCP tool schema contract snapshot (`tools/update_schema_snapshot.py` + `tests/snapshots/mcp_schemas.json`); CI JS/TS strict type-checking (`tsc --strict --checkJs`); lockfile-keyed pip caching; and 2-shard parallel Windows CI.
- **Repository cleanup & pre-release docs sync** (PRs #596, #619): trimmed root legacy clutter and packaged `runtime/mcp.config.json`; synced `README.md`, `ARCHITECTURE.md`, `SECURITY.md`, `docs/runbook.md`, and `tests/test_docs_truth.py`.

## 0.18.1 — 2026-12-21

- **Companion UI panel title renamed to `Essay Writer`**: updated the Antigravity sidebar and aux pane entrypoint titles (`essay_research` `_meta`), the `ui://essay-writer/sources.html` MCP resource name/title/description, the UI `app.title` (`en`, `zh-HK`, `zh-CN`), and the `open_sources` summary message from `"Sources & Citations"` to `"Essay Writer"` so the panel matches the plugin name now that it hosts all four tabs (`Progress & Review`, `Citations & Sources`, `Writing Sheet`, `Draft`).

## 0.18.0 — 2026-12-21

- **4-tab Companion MCP App UI (`src/essay_ui/` & `ui/sources/`)** (PRs #569, #570, #578, #579, #583, #586, #587, #589, #590, #592): added the standalone, stdlib-only SEP-1865 Companion UI (`ui://essay-writer/sources.html`, `text/html;profile=mcp-app`) backed by four app-only tools (`essay_ui_sources_state`, `essay_ui_writing_sheet`, `essay_ui_draft_state`, `essay_ui_draft_edit_sentence`, `visibility: ["app"]`) with:
  - **Progress & Review** tab: 5-node workflow graph, review round details, Final Word readiness, and adaptive Decision AI check pills (`provenance_store.py` float-free verdicts and checks).
  - **Citations & Sources** tab: Cited/Planned/Unused filters, formatted references, drafted-sentence quote backing, hover/click **Verification Proof** popover attributing Reviewer (AI) and Decision Model verdicts, and symlink-checked local PDF links.
  - **Writing Sheet** tab: interactive length-scaled section cards, target word counts, source excerpts, live word counters, autosave/save chips, and confirmation-gated skip.
  - **Draft** tab: flowing inline prose with scope-matched highlights, All/Flagged/Search filters, Reviewer & Decision Model notes, scoped Ask-in-chat drawer (with untrusted-data fencing), citation-locked inline sentence editing (`expected_ir_sha256` optimistic concurrency), and non-interactive read-only plain sentences.
  - Split essay module + auto-hiding version selector, automatic light/dark theme sync, 3-language UI chrome (`en`, `zh-HK` / `yue`, `zh-CN`), layout/typing/accessibility hardening, and deduplicated header question copy.
- **Hong Kong Traditional Chinese, Cantonese (`yue`), & Simplified Chinese UX** (PRs #573, #574, #575, #577, #580, #581, #582, #584, #585): added `essay_system(action="set_language")` and `workspace/ui_language.py` (`en`, `zh-HK`, `yue`, `zh-CN`) with natural HK university Cantonese code-switching, localized native confirmation popups and `*_localized` companion fields (while keeping citations, references, PDF quotes, and compiled `.docx` essays in academic English), hardened CJK/full-width bracket and IME citation parsing, O(N) scanning and ReDoS bounds, bilingual brief/referencing negation guards, and fast-path bare Chinese Harvard detection.
- **`fresh_start` roll-forward & hardening** (PRs #571, #572): added `fresh_start=true` on `essay_project(action="clone")` (reopening Version `N+1` at Stage 2 default or Stage 1 while preserving brief, voice profile, research files, and sources and clearing old plan/draft/verdicts), strict boolean checks, temp-file exclusions, and DB-alias guards.
- **Deprecated pre-v0.16 legacy JSON-folder support removed** (PR #588): removed legacy JSON-folder reading/compatibility code so non-`sequence.db` folders are ignored cleanly across project discovery, UI loaders, and backups (`1,083` lines removed).
- **Corporate-author short citations, pre-release docs audit, & UI screenshots** (PR #593): fixed `short_citation_for_record` and `essay_ui.sources_model` so corporate/institutional authors (e.g. `"World Health Organization"`) stay intact rather than splitting to `"Organization (2021)"`; added [docs/companion-ui.md](docs/companion-ui.md), [docs/ui-style.md](docs/ui-style.md), and 4 Retina screenshots under `docs/images/`; refreshed `README.md` with a concise zero-code student first half, per-app setup prompts, Mermaid flowcharts, and a reorganized operator/developer half; synced `ARCHITECTURE.md`, `THREAT-MODEL.md`, `SECURITY.md`, `CONTRIBUTING.md`, `GLOSSARY.md`, `HISTORY.md`, `AGENTS.md`, `docs/antigravity-setup.md`, `docs/dsh-setup.md`, `docs/gates.md`, `docs/operator-log.md`, `docs/refusals.md`, `docs/runbook.md`, `docs/testing.md`, and `docs/workflow.md`.
- **Tooling & CI maintenance** (PRs #568, #576, #591): cleared CodeQL test URL alerts via `urlsplit`, clarified explicit `Reviewer (AI)` and `Decision model` popup attribution, and extended `tools/pin_audit.py` to detect frontend source-string pins (`.ts`, `.tsx`, `.js`, `.mjs`, `.css`).

## 0.17.1 — 2026-12-20

- **Docs polish** (PR #557): updated [SECURITY.md](SECURITY.md) (`--attach-dsh` and `mcp_form_elicitation: false` clarification), broadened `README.md` `## Quick Start` with `MCP` spec date prefixes, `.tar.gz` sdist / `./bootstrap.sh` note, and `dsh` references, and clarified [docs/dsh-setup.md](docs/dsh-setup.md) (`Grok Bot` vs `Grok Build`, `DSH_NODE_EXECUTABLE`, `--plugin-dir` updates, and env forwarding).
- **Whole-module delete confirmation & `previewFingerprint` removal** (PR #559): migrated `essay_project(action="delete")` onto `confirm_mw` (`.pending-module-delete/<tx_id>.json`, MCP `2025-11-25` Form Elicitation, `2026-07-28` MRTR `InputRequiredResult`, and chat fallback) with expanded snapshot hashing and atomic claim; removed `previewFingerprint` from all 8 MCP tool `inputSchema`s and stopped reading caller-supplied `previewFingerprint`.
- **Legacy pre-vNext cleanup** (PRs #558, #560, #561, #562, #563): removed zero-caller functions, retired legacy modules (`word/draft_from_review.py`, `specialists/`, `workspace/user_place.py`, `diagnostics/build_status.py`, `brief/basics_opening.py`, and retired prompts), and retired 10-stage helpers and tests across `brief/`, `model_contract.py`, `diagnostics/`, `word/`, `research/`, `workspace/`, `citations/`, and `install/setup.py`; synced [docs/refusals.md](docs/refusals.md), [docs/model-contract.md](docs/model-contract.md), [ARCHITECTURE.md](ARCHITECTURE.md), and [THREAT-MODEL.md](THREAT-MODEL.md) (`9,300+` lines removed in the cleanup PRs while keeping `85%+` branch coverage).
- **Snapshot/FIFO hardening & legacy `pack_backup` pruning** (PR #564): hardened `_sha256_file_bytes` (`confirm_mw.py`) and `_read_regular_file_nofollow` (`pack_backup.py`) with `O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK`, `S_ISREG`, and leak-free `try/finally` (`fd = -1`) ownership transfer; added fail-closed `os.walk` `onerror` and post-`load_latest_manuscript()` WAL-symlink TOCTOU guard; stripped `internal_preview_fp` in `_scrub_mcp_data_value`; switched `_read_json_object` and `verify_sequence_backup` to `_read_regular_file_nofollow`; and removed the last 6 zero-caller legacy `pack_backup` helpers.
- **Quality guardrails** (PR #565): enabled pytest `addopts = "-ra --strict-markers"` and `filterwarnings = ["error"]` (zero global ignores, fixing duplicate-ZIP fixture scopes and closing SQLite, file, and `HTTPError` handles); enabled `mypy` `warn_unreachable = true` globally plus strict overrides on leaf packages (`essay_writer.domain.*`, `decision_model.*`, `camp_cite.*`) while preserving all runtime/security validation guards and macOS/Linux platform neutrality; enabled `branch = true` coverage (floor **83%**, baseline ~85%, silent `no-sysmon` fallback on Python 3.12–3.13); and added selective high-signal Ruff `RUF`/`SIM` rules.
- **`python-mcp-bootstrap` `v0.5.1` re-vendor** (PR #566): updated `src/essay_writer/_vendor/VENDOR.json` and references to `v0.5.1` (`bbde0b9`, CI/security/reproducible-build patch release with byte-identical runtime digests).

## 0.17.0 — 2026-12-20

- **Dual-era MCP `2025-11-25` floor & full `2026-07-28` spec compliance** (PR #552): added native `2026-07-28` MRTR `InputRequiredResult` confirmation pop-ups with allowlisted resumption, `base_ir_sha256` staleness checks, cross-action refusal, and `chat_fallback` support; replaced deprecated `enum`/`enumNames` elicitation schemas with `oneOf` `TitledSingleSelectEnumSchema` validated against both `2025-11-25` and `2026-07-28` models; added explicit `ToolAnnotations` across all 8 writer and reviewer tools; returned JSON-RPC `INVALID_PARAMS` (`-32602`) for unknown or wrong-seat tool calls without echoing caller tool names; enforced the `2025-11-25` minimum protocol version on both servers via `ServerMiddleware` (`UNSUPPORTED_PROTOCOL_VERSION` / `-32022`); and deduplicated capability extraction using `CLIENT_CAPABILITIES_META_KEY`.
- **Official DeepSeek Harness (`dsh`) host adapter** (PRs #553, #555): added `essay-writer --attach-dsh` (`--dsh-profile`, `--plugin-dir`, `--no-reviewer`) to atomically write and register a local 5-file plugin bundle (`~/.essay-writer/dsh-plugin` by default) with nested `config:` rows in `cordis.patch.yml`, server timeouts (`300000ms` writer / `120000ms` reviewer), safe non-empty trimmed `!!js` `Object.fromEntries(...)` env forwarding (zero secrets written to disk), symlink/checkout/YAML/CLI guards, Electron profile-lock fallback and desktop reload reminder, automatic bundle refresh during `essay-writer --update`, and [docs/dsh-setup.md](docs/dsh-setup.md).
- **Tailored confirmation pop-up copy** (PR #554): added action-specific elicitation pop-up messages for `delete_project` and `restore_backup` in `confirm_mw.py`.
- **README MCP portability guide**: added a copy-paste standard `mcpServers` stdio JSON snippet under `README.md` alongside directly verified host versions and compatible local stdio MCP client notes.

## 0.16.6 — 2026-12-20

- **MCP session diagnostics on `essay_system(action="health")`** (PR #550): exposed negotiated `mcp_protocol_version`, privacy-filtered `mcp_client_capabilities`, and `mcp_form_elicitation` inside `data.health` (omitting `client_info`, unexpected top-level keys, and arbitrary nested values; scrubbing capability subkeys and extension keys with bounded node/key inspection caps at `64`); updated `_extract_request_capabilities(ctx)` to prefer `session.client_capabilities` over `session.client_params.capabilities`, read per-request `io.modelcontextprotocol/clientCapabilities` metadata instead of `_meta["capabilities"]`, and preserve explicit empty `{}` capabilities separately from missing/no-session `None`.

## 0.16.5 — 2026-12-20

- **Word import, Track Changes, & OOXML archive hardening** (PR #540): preserved Unicode word characters, diacritics, CJK, and underscores in Track Changes diffs and fallback paths; added `<w:br/>`/`<w:tab/>` symmetry inside `<w:del>` runs; hardened OOXML archive/path validation and extracted `src/essay_writer/word/docx_ooxml.py`; and hardened comment extraction, V2+ roll-forward import, and citation re-linking.
- **PDF extraction, quote anti-fabrication, & two-column layout** (PRs #541, #543): gated fallback extractors on `pdf_magic` and PDF 1.7 `#XX`-escape-aware `/Encrypt` detection; refused symlinked ancestors in `open_for_citation`; hardened quote anti-fabrication, numeric sign/scale/range extraction, and page-scoped citation verification; and fixed two-column PDF reordering (`column_switches >= 2` plus baseline-clustered visual line grouping) so inline-italic academic lines stay in reading order.
- **`camp_cite` specification, conversion, & `.docx` security parity** (PRs #542, #543, #546): hardened standalone stdlib-only `camp_cite` across `.docx` archive/path security (matching `essay_writer` parity including ZIP symlinks, `.rels` bounds, trailing double-slash `word//`, whitespace/trailing-dot segments, and UTF-32 `<!DOCTYPE`/`<!ENTITY` checks, locked into `tests/test_docx_security_parity.py`), legal case/statute conversion across all six directed style pairs, lint precision/recall, and dirty metadata/name normalisation.
- **Phase 1 brief intake, rubric parsing, & style auto-detection** (PR #544): prevented lxml proxy `id()` reuse from dropping `.docx` table cells (`extract_docx_text` preserves block order); hardened word-band/clash parsing (year/grade-band rejection, `not exceeding`, minimum-only, `±X%`, component isolation); added multi-page and AU/UK rubric support (`HD/D/C/P/F`, decimal/point weights); extracted `src/essay_writer/brief/referencing_detect.py` preserving bare `"Harvard"` → `harvard_ctr` and choice-vs-conflict wording; fixed genre precedence, display module codes (`LAW204A`, `COMP-3012`, `BUS_501`), mark-scheme anonymous-marking overrides, and `upload_file` confinement.
- **Writing-sheet extraction, stylometry calibration, & Gate 1–4 hardening** (PR #545): extracted `src/essay_writer/word/writing_sheet_extract.py` and `src/essay_writer/domain/stylometry_cleaning.py`; fixed `id(tc)` cell drops and renamed-OPC XML `<!DOCTYPE` checks; handled messy Word, Google Docs, LibreOffice, and Apple Pages writing-sheet edits; stripped bibliography, table, diary, and citation noise before stylometry calibration; fixed constituent-sentence seed attribution, `student_expanded` AI-padding checks, and the em-dash bypass; and reduced Gate 1–4 false positives (quotes, proper nouns, universal acronyms with parenthetical-bypass closure, hyphenation roles, conclusion echoes) while keeping real defects caught and plain/second-language voice intact.
- **Handoff, backups, SQLite crash recovery, & updater safety** (PR #546): extracted `src/essay_writer/store/sequence_db_recovery.py` (keeping `sequence_db.py` the sole `sqlite3` importer and zero `-wal`/`-shm` sidecars); fixed hot-journal deadlocks, stale sidecar cleanup, `PRAGMA quick_check` validation, online-backup snapshots, and full-ancestor lock symlink refusal; hardened `sequence_handoff.py` and `pack_backup.py` (symlink/zip-slip/ratio bounds, dotfile/log/lock exclusion, local-path scrubbing, archived & legacy `0.9.x` read-only protection, atomic rollback); and hardened `install/update.py` (repo-pinned asset URLs, bounded tar streaming, PAX/duplicate checks, redaction).
- **Research discovery, retraction fail-safes, deduplication, & download recovery** (PR #547): consolidated bounded, stdlib-only `canonical_doi` into `camp_cite.identifiers`; enforced fail-safe OR retraction across buckets, preprint twins, backfill, decision reranking, snowball seeds, offline saves, and merge/refresh paths while keeping `retracted_by_registry` and honest OpenAlex-only notices intact; hardened JATS/HTML stripping, placeholder-abstract checks, malformed JSON guards, Unicode/CJK transliteration, preprint-vs-published deduplication, truncated/paywall download recovery, upload filename safety, and `safe_url.py` SSRF/CRLF/IPv4/redirect confinement.
- **ReDoS hardening & contract guards** (PR #548): eliminated adjacent overlapping whitespace/optional-delimiter backtracking across 28 compiled regexes (preserving NBSP/Unicode whitespace and multiline heading semantics); added a linear, zero-allowlist `re._parser` AST contract test and expanded adversarial payloads in `tests/test_security_and_ownership_contracts.py`; marked `tests/test_state_write_allowlist.py` as a `contract` test; and fixed a Hypothesis uniqueness collision in `tests/test_harvard_properties.py`.

## 0.16.4 — 2026-12-19

- **Auditable Decision AI provenance (technical/operator audit trail)** (PR #538): added `src/essay_writer/decisions/provenance_store.py` recording bounded, secret-free, float-free provider/model and fallback-hop run records in a hidden `0600` symlink-guarded sibling file (`.decision-audit-provenance.json`, `<= 32 KiB`, `<= 32` runs, strict integer `schema_version: 1`, `scrub_local_paths(redaction.scrub(...))`, excluded from backups, exports, and support bundles), keeping `.decision-audit-cache.json` strictly for cached verdicts and sentinels; wired all four stages (`discovery_rerank` including search and snowballing, `plan_audit`, `claim_audit_text`, and `claim_audit_visual`); enforced module-level and version-level archive immutability on read-only `essay_review(action="inspect")` and `essay_research(action="lint_claim_graph")`; and surfaced an aggregated `decision_ai_audit` summary inside `<module>-provenance.json` only when Decision AI ran (leaving `provenance_events` unchanged and keeping raw model IDs out of student-facing `<module>-findings.docx`).
- **Non-blocking Phase 4 cohesion guidance** (PR #538): updated isolated reviewer instructions (and regenerated `tests/snapshots/prompts.json`) to note concrete cross-section repetition (repeated thesis statements, duplicated definitions, abrupt structural seams) strictly as non-blocking advisory feedback — never failing a draft over transition style, never adding stock AI transition phrases, and preserving plain or second-language student voice.
- **Honest OpenAlex-only retraction notices** (PR #538): added `retracted_registries` to `check_two_registry_existence` and replaced dead-end verification wording on OpenAlex-only flags with clear notices distinguishing Crossref-confirmed absence of a retraction notice (HTTP `200 OK` match) from unconfirmed Crossref lookups while keeping the fail-safe OR retraction block intact.
- **Visual Lane Beta visibility, graduation criteria, & domain scope** (PR #538): labelled optional PDF chart/table checking (Visual Lane) as Beta / experimental across `README.md`, [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md), [docs/decision-calibration-report.md](docs/decision-calibration-report.md), and Phase 4 chat guidance (`antigravity_skill.md`); added explicit Beta graduation criteria in `docs/decision-calibration-report.md` §4.5; noted where Decision AI helps most; broadened the STEM benchmark-scope caveat across `LitSearch`, `SciCiteVal`, `SemanticCite`, and `MuSciClaims`; and synced [THREAT-MODEL.md](THREAT-MODEL.md), [SECURITY.md](SECURITY.md), and `tools/calibrate_decisions.py`.

## 0.16.3 — 2026-12-19

- **Pin reduction pass 2** (PR #523): replaced remaining source-string pins with observable behavioural assertions, ratcheted the `pin_audit` ceiling from `29` down to `18`, and synced `THREAT-MODEL.md` I15 and `docs/refusals.md`.
- **Obsolete legacy file removal** (PR #524): deleted 18 obsolete tracked files (pre-`v0.12` pilot/memo/inspect docs, scripts, tests, and legacy `.cursor/` files) and updated CI, `MANIFEST.in`, and doc-truth checks (`tests/test_docs_truth.py`). (The earlier skill migration in PR #522 was subsequently removed in PR #524.)
- **Calibration report update** (PR #525): added verified `18/90` balanced Vertex AI `MuSciClaims` partial results to `docs/decision-calibration-report.md` (the production Visual Lane remains 3-label `claim_multimodal_audit_v4`).
- **Minimal-comments standard and core function decomposition** (PRs #526–#530): added `CODING_STANDARDS.md` §5 (*Minimal comments*) and decomposed 8 oversized functions across `src/essay_writer/citations/cite_open.py`, `src/camp_cite/engine.py`, `src/camp_cite/styles/`, and `src/essay_writer/decisions/claim_audit.py` into small typed helpers with no behaviour change.
- **Property-test generator fix and test-suite tidy-up** (PRs #531–#535): excluded `http:`/`https:` tails in the non-HTTP scheme Hypothesis generator property test, split both large decision test monoliths (`test_decision_client_and_rerank.py` and `test_decision_audit.py`) into feature-aligned modules, consolidated duplicate workspace and PDF builders into `tests/helpers.py`, and codified `CODING_STANDARDS.md` §6 and `docs/testing.md`.
- **Static-check tightening, PR template, and Boy Scout Rule** (PR #536): enabled `RUF100` under `[tool.ruff.lint]` and `check_untyped_defs`, `warn_redundant_casts`, and `warn_unused_ignores` under `[tool.mypy]` (removing 4 stale `# type: ignore` comments and 85 unused `# noqa` directives with zero AST or runtime changes), added `.github/PULL_REQUEST_TEMPLATE.md` (shipped in `MANIFEST.in`), and added `CODING_STANDARDS.md` §7.
- **CI maintenance** (PR #466): bumped `github/codeql-action/upload-sarif` from `4.39.5` to `4.39.6`.

## 0.16.2 — 2026-12-19

- **Front-door, architecture, glossary, and first-run alignment** (PR #516): updated `README.md`, `ARCHITECTURE.md` (documenting `camp_cite/`, `decision_model/`, `decisions/`, `prompts/`, and `runtime/`), `GLOSSARY.md`, `HISTORY.md`, `Essay-writer/README.md`, `uploads/README.md`, and both byte-identical `FIRST-RUN.txt` files to describe the 5-phase flow, Stops 1–4, Linux quick-start, and all three referencing styles accurately.
- **Security, Decision AI, operations, and contributor docs** (PR #517): updated `SECURITY.md`, `THREAT-MODEL.md` (removing retired spawner wording and documenting `camp_cite` boundaries, `.pending-rollforward/`, hidden vs. plain credential prompts, and `0600` inventory), `src/decision_model/README.md`, `docs/decision-reranker-setup.md`, `docs/verification-methodology.md`, `docs/decision-calibration-report.md`, `docs/antigravity-setup.md`, `docs/runbook.md`, `docs/operator-log.md`, `docs/testing.md`, `docs/gates.md`, `AGENTS.md`, `CODING_STANDARDS.md`, `CONTRIBUTING.md`, and `.github/ISSUE_TEMPLATE/bug_report.md`, adding the 3-item **Pre-Release Quick-Scan Check** to `docs/runbook.md` and `CONTRIBUTING.md`.
- **Writing helpers, referencing guides, and workflow docs** (PR #518): aligned all four writing helpers, all three referencing guides (keeping the runtime Harvard mirror byte-identical and fully cross-linking the trio), `tools/doc_templates/workflow.md` / `docs/workflow.md` (`reflective_diary`, Stops 1–4, V2+ Track Changes, and current Phase 2–3 actions), `docs/templates/review.md`, `docs/samples-study.md`, `docs/writing-type-checklist.md`, `docs/memo-how-it-works-note.md`, and `docs/model-contract.md` with live `v0.16.x` behaviour.
- **Prompt cleanup, bot/refusals/verify-skill docs, and doc-freshness checks** (PR #519): pruned 25 unused 10-stage prompt sections, updated live operator/chat/craft/reviewer/status prompts, `tools/doc_templates/bot.md` / `docs/templates/bot.md`, `docs/refusals.md` (adding live vNext MCP `error_code` / `WorkflowGateError` refusals), `docs/pilot.md` (pre-`v0.12` archive banner), and `.cursor/skills/verify-essay-writer/` docs; trimmed `src/essay_writer/prompts/vnext/instructions.md` to `5,652` UTF-8 bytes; regenerated `tests/snapshots/prompts.json`; and added four contract-marked mechanical doc-freshness tests to `tests/test_docs_truth.py`.
- **Source-pin reduction** (PR #520): replaced all 8 `inspect.getsource` pins and 16 `source-string` pins across 8 test modules with observable behavioural assertions (`test_mac_sequence_folder.py`, `test_cloud_debug_default.py`, `test_grok_build_status_tips.py`, `test_debug_log_wipe.py`, `test_source_floor.py`, `test_citation_shape.py`, `test_debug_log.py`, and `test_first_run.py`) and ratcheted the `pin_audit` ceiling from `53` down to `29` (`getsource: 8 → 0`) across `tools/run_gates.py`, `.github/workflows/ci.yml`, and `tests/test_pin_audit.py`.

## 0.16.1 — 2026-12-19

- **`ir_sha256` freshness guard on `essay_review(action="record_verdict")`** (PR #512): validates that the supplied `ir_sha256` matches the current saved draft before sealing a verdict, returning a `review-stale-draft` refusal (`data={"stale_draft": true}`, omitting `current_ir_sha256`) on mismatch; synced [docs/refusals.md](docs/refusals.md), reviewer instructions, prompt snapshots, `tools/release_acceptance.py`, and the CI wheel smoke test.
- **Post-`v0.16.0` decision-runtime hardening pass** (PR #513): guarded float and expiry parsing against `OverflowError`/`ValueError` so malformed huge JSON integers degrade cleanly to `invalid_response` fallback; folded effective `SentinelConfig` into `evaluate_check` cache keys; enforced a stable `fingerprint_salt >= 16` bytes for `HardenedFileCacheStore` inside `DecisionRuntime` alongside nested shape validation, dict-key scrubbing, and accurate FIFO docs; switched `EssayWriterCredentialBroker` to a per-process random salt via `salted_credential_fingerprint`; added single-flight refresh locking and token-checked `invalidate()` to `GoogleOAuthTokenCache`; aligned distribution-wins probability handling in `plan_audit.py` and `rerank.py`; and deduplicated shared constants and scrubber regexes with public exports and regression tests.
- **`MuSciClaims` benchmark results, job-based calibration report, & docs/prompt alignment** (PR #514): recorded benchmark-only TypeSafe AI (`jev-1.16.0`) 90-item `MuSciClaims` results and partial Vertex AI `gemini-decision-2` results (`15` clean 3-label, `12` 4-label, `n = 12` directional overlap only; paid `global` Preview DSQ `429` throttling); reorganised [docs/decision-calibration-report.md](docs/decision-calibration-report.md) into a job-based layout with **Overall Performance at a Glance**, a **With Decision AI vs. No Decision AI (Control)** table, a 5-model-family scorecard, and 17 non-clipping bar-only Mermaid charts; aligned [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md) (`setup.secrets.json` for `ESSAY_WRITER_DECISION_MODEL`, `auto` order), [docs/verification-methodology.md](docs/verification-methodology.md), [THREAT-MODEL.md](THREAT-MODEL.md), [SECURITY.md](SECURITY.md), [src/decision_model/README.md](src/decision_model/README.md), [docs/antigravity-setup.md](docs/antigravity-setup.md), workflow docs, prompts (`typesafe` CLI options and `ir_sha256`), snapshots, and onboarding test pins. Production TypeSafe AI remains strictly text-only (zero `TypeSafe-Danger-Zone-*` headers) and the Visual Lane prompt remains 3-label `claim_multimodal_audit_v4` + shared reducer.

## 0.16.0 — 2026-12-19

- **Portable stdlib-only `decision_model` package extraction** (PR #506): extracted the decision runtime into pure stdlib-only `src/decision_model/` with 5 hardened host seams, frozen `CheckSpec`/`CheckResult` contracts, zero `essay_writer` imports, a standalone `README.md`, and `py.typed`, wired back via the thin `src/essay_writer/decisions/` adapter.
- **Decision runtime hardening, OpenRouter fallback chain, & TypeSafe AI integration** (PR #507): added fair deadline slicing, `strict_403_auth=True`, HTTP `529 Overloaded` classification with `Retry-After` propagation, per-provider `noul` `criteria`, NAT64 `64:ff9b::/96` blocking, finite/cumulative read deadlines, anchored secret redaction that preserves bracketed academic notation, `InMemoryCacheStore` 128-bucket LRU capping, `slots=True` on `PlanContradictionCarryForward`, sentinel-aware `evaluate_check` cache keys, `DEFAULT_PROVIDER_MODELS`, the built-in OpenRouter fallback chain, direct TypeSafe AI (`jev-1.16.0`, Text Lane only), and `auto` provider order **Google AI Studio → TypeSafe AI → OpenRouter → Google Cloud**.
- **Verification prompt & reducer upgrades** (PR #508): upgraded Text Lane claim auditing to 4-label `claim_audit_v5` (`supported` / `overclaims` / `contradicted` / `not_addressed`; `uncertain` abstention-only; Visual Lane kept on 3-label `claim_multimodal_audit_v4`), upgraded injection screening to `sentinel_v2` with contrastive `_rev`/`_fit`/`_support` rerank questions, upgraded Stop 1 to `plan_audit_v4` (`partial_or_weak` / `not_addressed`, keeping `PLAN_CONTRADICTION_MIN_PROB = 0.60`), added scoped `title_only` rerank rescue and the advisory-only Phase 2 `pXX_counter` badge, and updated `tools/calibrate_decisions.py`.
- **UX-first plain British English docs, calibration report, & follow-ups** (PR #509): rewrote [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md) and [docs/verification-methodology.md](docs/verification-methodology.md) in plain British English with a single source-of-truth label table, Mermaid diagrams, live OpenRouter Decisions API lookup guidance, and TypeSafe *When to act on confidence* rationale; updated [docs/decision-calibration-report.md](docs/decision-calibration-report.md) with Step 0–PR C results, charts, and margin-gate ablation; completed a British English MCP copy audit and [THREAT-MODEL.md](THREAT-MODEL.md) sync; set `CheckSpec.sentinel_version = "sentinel_v2"`; and synced contrastive rerank probes in `tools/calibrate_decisions.py`.
- **OpenRouter per-request ZDR / no-training enforcement**: enforced `"provider": {"zdr": true, "data_collection": "deny"}` on every OpenRouter request on the wire (never sent to Google AI Studio, Google Cloud, or TypeSafe AI), with [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md) and [THREAT-MODEL.md](THREAT-MODEL.md) updated accordingly and noting that account-level OpenRouter privacy preferences can also be set if desired.

## 0.15.4 — 2026-12-19

- **Student-first Decision AI setup guide & `auto` provider priority reorder** (PR #504): rewrote [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md) in plain British English for non-technical students (no Terminal, no coding, copy-paste Antigravity App prompts, and a plain-English privacy overview), moving operator CLI/env-var/troubleshooting commands under **Operator Reference**; reordered `auto` Decision AI provider priority to **Google AI Studio → OpenRouter → Google Cloud** in `decision_client.py` (`_resolve_decision_health_state`, `_configured_providers`, and `primary_configured_provider(gemini_only=True)`); scoped Phase 4 dual-lane `auto` cache keys in `decision_audit.py` so OpenRouter (Text Lane) and Google Cloud (Visual Lane) cache cleanly without redundant calls; and synced [docs/verification-methodology.md](docs/verification-methodology.md) and [docs/decision-calibration-report.md](docs/decision-calibration-report.md).

## 0.15.3 — 2026-12-18

- **Decisions API parser validation & monotone reducers with `"uncertain"` abstention** (PRs #497, #498): validated closed-set `choice` probability distributions (`[0.98, 1.02]` sum tolerance and allowed-key enforcement) and salvaged partial rerank triples cleanly; upgraded claim and plan reducers (`plan_audit_v3`, `claim_audit_v4`, `claim_multimodal_audit_v4`) to monotone probability rules with explicit `"uncertain"` abstention and added batch-level prompt-injection sentinel screening (`sentinel_v1`) to Stop 1 plan auditing.
- **Decisions API auth resilience, Phase 4 solo batching, & plain-English fallback notices** (PR #501): hardened atomic provider auth failure handling and OAuth exclusion coverage, increased `google_cloud` solo Phase 4 Text Lane micro-batching to 12 claims with a `1.0s` `429` retry pause, and surfaced plain-English `decision_fallback` notices when Stage 1 falls back to a backup provider or local checks.
- **Offline calibration CLI, 4-vendor calibration report, verification methodology, & setup guide updates** (PRs #499, #500, #502): added `tools/calibrate_decisions.py` for offline calibration metrics and threshold sweeps; published [docs/verification-methodology.md](docs/verification-methodology.md) and [docs/decision-calibration-report.md](docs/decision-calibration-report.md) documenting the full Deterministic → Stage 1 Decision AI → Stage 2 Isolated Reviewer pipeline and 4-vendor (`1,097` live evaluations) calibration proof; and updated [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md) with Google Cloud Free Trial / spend-cap / `429` troubleshooting plus a 1-key-first setup ladder (Google AI Studio → OpenRouter → Google Cloud).

## 0.15.2 — 2026-12-18

- **Phase 4 grounding advisory piggybacks, slot-level secondary attribution, & cache integrity** (PR #492): bumped claim-grounding prompts to `claim_audit_v3` / `claim_multimodal_audit_v3`; added opt-in `mark_secondary` slot formatting (`[secondary via srcXX]`), slot-safe truncation, and scrubbed `authors` metadata across Text and Visual lanes; added non-blocking advisory piggybacks (`secondary_citation_risk` in both lanes gated on direct anchors and passage cues, and Text-only `close_paraphrase_verify` when non-quoted prose has `>= 12` words) with `merge_priority_audit_sentence_ids` 4-tier prioritization and reviewer plumbing; pruned orphan cache entries and enforced full-budget shrink integrity in `.decision-audit-cache.json` while reporting exact Visual Lane `question_count` diagnostics.
- **Non-blocking prompt-injection sentinels across Discovery & Phase 4** (PR #492): added `sentinel_v1` (`prompt_injection_detected`, tri-state `>= 0.75`) in Phase 4 grounding and Place 1 discovery/snowball reranking (`allow_partial=True` before OpenRouter/byte caps), persisting single-source sentinel results in schema v2 `.decision-audit-cache.json` (`sentinel`, capped at `256` entries with `_MEM_SENTINEL_CACHE` parity) while warning across all participating sources on multi-source batches without cache poisoning, surfacing `untrusted_source_warnings` / `untrusted_source_warning` with zero floats and never blocking compile, search, or `record_verdict`.
- **APA 7th quote punctuation, `camp_cite check` style lints, & sandbox test portability** (PR #494): fixed APA 7th sentence-ending period placement inside closing double quotation marks; fixed `camp_cite check` missing-year matching (`ref-missing-year`), added cross-style reference lints across `apa7` and `harvard_ctr`, tightened `camp_cite check` verdict and MCP descriptions, and made `tests/test_verify_essay_skill.py` portable in sandboxes without `ps`.
- **Cite Them Right (13th ed.) upgrade for `harvard_ctr`** (PR #495): upgraded UK Harvard (`harvard_ctr`) to strict **Cite Them Right (13th ed.)**, dropping 12th-edition output (omitted publisher place, `Available at: https://doi.org/...` without trailing period, unelided en-dash ranges, sentence case with lowercase after colon including quoted subtitles, G2.2 `(in press)` accessed dates, G17.3 single-quoted roman datasets, G33 Generative AI formats, italicized *et al.* for 4+ authors in text with full reference author lists, strict 13th-only `check()` lints, `test_ctr13_regressions.py`, and synced referencing docs/runtime mirrors).

## 0.15.1 — 2026-12-17

- **Shared Decisions API client & architecture hardening** (PRs #481, #485): converged opt-in semantic auditing onto 3 focused modules (Discovery Rerank, Stop 1 Contradiction Radar, and Two-Lane Claim Grounding), retiring single-pass rubric coverage auditing while preserving `ReviewContext.priority_rubric_criteria` and the zero-float qualitative contract; hardened generic `score` wire validation (`[0, N-1]`), per-item partial refusal salvage with strict-mode refusal rejection, OpenRouter 24,000-estimated-token payload caps, per-provider `auto` sub-deadlines, model-family routing guards, provider-scoped burst circuit-breaking, and unified fail-closed cache provider compatibility (preventing `"auto"` fallback poisoning) while preserving bracketed academic notation (`[P1]`, `[S2]`, `[C14]`, `[R1]`) inside JSON-escaped fields.
- **Discovery rerank hardening** (PR #487): added explicit discipline-fit and argument-support floors with monotonic `title_only` handling, decoupled `study_type` from topical relevance (`other_or_unclear_type`), replaced the `0`-char abstract shrink tier with batch-size shrinking at a `200`-char floor, pre-sorted co-citation snowball batches and fixed post-verdict sort inversions, and hardened outbound query scrubbing against PII, secrets, double-encoded HTML entities, `file://` URIs, and local paths.
- **Stop 1 Contradiction Radar** (PR #486): narrowed Stop 1 plan auditing (`plan_audit_v2`) to high-confidence per-`(claim, source)` direct contradictions (`P >= 0.60`), skipping `counter_evidence`/`method_critique` nodes, retiring low-signal `plan-evidence-semantic-weak` warnings, tagging fallback passages (`page_match_status`), enforcing a `>= 300`-char excerpt floor, and adding read-only zero-migration carry-forward (`load_unresolved_plan_contradictions`) into Phase 4.
- **Unified Two-Lane Claim Grounding, source-affinity micro-batching, & schema v2 per-claim cache** (PRs #484, #488, #489, #490): unified Phase 4 text and visual grounding into `audit_draft_grounding` (Visual Lane resolved first with Gemini-only metadata-stripped, annotation/form/attachment/forbidden-token-guarded single-page `application/pdf` slices using length-verified stream skipping and bounded streaming save, falling back to full-color RGB Sub-filtered `>= 110` DPI PNGs with annotations disabled; mixed text+visual sentences bundled cleanly; `_merge_semantic_claim_flags` removed); added `[srcXX]` source attribution slots, `<= 250`-char `preceding_sentence` context, integrated-quote auditing, lexical page-range ranking, Stop 1 carry-forward priority, shared probability-fusion reducer (`claim_audit_v2` / `claim_multimodal_audit_v2`), 8-value `semantic_audit_status` enum, and zero-float integer `semantic_audit_coverage`; upgraded Text Lane to greedy source-affinity micro-batching up to 60 sentences (`<= 5` claims/batch, `>= 400`-char floor, capped concurrency with `8s`/`25s` budgets) and upgraded `.decision-audit-cache.json` to `schema_version: 2` with per-claim keys and independent `0600` LRU namespaces (`plan: 64`, `claim: 512`, `claim_multimodal: 128`, `<= 256 KiB`).

## 0.15.0 — 2026-12-17

- **Optional neural decision reranker & zero-terminal onboarding** (PRs #472, #473, #474, #475): added a stdlib Decisions API client supporting Google Cloud (`gemini-decision-2` via `authorized_user` ADC), Google AI Studio (`gemini-decision-2`), and OpenRouter (`microsoft/microsoft-decision-1.1` default with optional `ESSAY_WRITER_DECISION_MODEL`), keeping the free built-in local ranker as default; added private macOS key dialogs (`--set-keys`), free auth probes (`--test-keys`), key removal (`--clear-key`), cross-platform provider switching and free-only pause (`--set-provider`), structured secret-free debug events, and [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md).
- **Reranker hardening, redaction, and onboarding polish** (PRs #476, #477): added fail-closed provider and model validation, duplicate DOI/title neural verdict propagation, calibrated high-fit title-only and publisher placeholder-abstract handling, end-to-end monotonic deadlines across OAuth/retry/fallback hops, UTF-8 batch byte budgeting, JSON `null`/camelCase wire tolerance, split-DOI `PREVIEW -> SAVE` metadata merging, stale provider-pin cleanup and pasted-whitespace trimming, troubleshooting health-code mappings, and hardened linear-time secret redaction for quoted/multi-token headers and Google OAuth tokens.
- **Research & drafting performance** (PRs #471, #478, #479): parallelized two-registry provenance verification (`save_verified_evidence` and concurrent Crossref/OpenAlex checks in `check_two_registry_existence`), wave-parallelized `backfill_missing_abstracts` with a 10-second wall-clock cap and priority/429 invariance, updated the Antigravity skill and startup instructions for parallel lightweight PDF screening and parallel body-section drafting, and refactored `handle_camp_cite` into an action dispatch map.

## 0.14.0 — 2026-12-17

- **Research intelligence & evidence curation** (PRs #454, #455, #458): added source relevance filtering, RCS summaries, passage extraction, plan evidence audit, `prune_evidence`, plan-ranked downloads, co-citation snowball ranking, and bounded abstract backfill.
- **Claim grounding, review, and Word authoring** (PRs #456, #457, #459): added full-page claim grounding, Gate 1 advisories, bounded drafting slices, 3-way review, standalone-digit page boundary footnote guard with heuristic full-source fallback, native inline Word charts with visual previews, and voice-safe prose tightening.
- **Modular architecture & security hardening** (PRs #460–#465): deepened the domain grounding index and unified per-call sequence evaluation, retired the legacy `citations/harvard` facade in favor of `camp_cite_adapter`, deepened the Camp Cite `StylePlugin` contract, extracted Phase 2 `engine/research_ops` and unified `search_state` indexing, slimmed Word import via `docx_primitives` and `camp_cite_adapter`, and unified confirmation dispatch, roll-forward execution, elicitation smuggling defense, and backslash symlink confinement.
- **Bootstrap & CI reliability** (PRs #467, #468, #469): vendored `python-mcp-bootstrap` v0.5.0 with two-stage bootstrap starters, operator guides, threat model, and sdist starter-manifest checks; standardized 31 tight ReDoS timing checks to `time.process_time()` with `>= 0.5s` ceilings plus a contract ratchet.

## 0.13.1 — 2026-12-16

- Expanded referencing support to all **17 official-handbook source types** (`journal_article`, `book`, `book_chapter`, `report`, `thesis`, `webpage`, `news_article`, `preprint`, `other`, `software` including generative AI/LLMs, `social_media`, `audiovisual`, `legislation`, `case_law`, `conference_paper`, `dataset`, `standard`) across APA 7th Edition, UK Cite Them Right Harvard, and Australian Harvard, with unified coercion (`camp_cite.coerce`), statute pinpoint locators (`s.`, `ss.`, `art.`, `cl.`, `sch.`, `§`/`§§`), sparse `EvidenceRecord` extensions preserving legacy hashes, and updated official-handbook referencing guides.
- Added full **Australian Harvard (`harvard_au`, UNSW / Classic Australian)** support as an isolated Camp Cite style plugin with 3-way `generate`, `check`, and `convert` (`harvard_ctr ↔ apa7 ↔ harvard_au` across all 6 conversion pairs), plus [docs/referencing-harvard-au.md](docs/referencing-harvard-au.md).
- Integrated 3-style referencing across Essay Writer: guarded UK/HK/AU brief auto-detection (reading-list pre-filtering, unified negation, institutional header/rubric scoping, keeping bare `Harvard` defaulting to UK Cite Them Right), style-aware Word `.docx` rendering, and Version 2+ edited-Word re-linking (comma-free narrative stripping, Australian legislation re-linking, secondary-citation primary locators, `n.d.`/`n.d.a`, dash-normalized page ranges, UNSW reference recognition, and style-aware critical-review deliverables).
- Hardened referencing compliance and parser safety across all 3 styles: line-by-line CSL and handbook compliance fixes, linear-time regex and parser bounds, control/bidi character sanitization, and zero contract-pin growth (`MAX_PINS = 53`).

## 0.13.0 — 2026-12-16

- Added **Camp Cite** (`src/camp_cite/`), an isolated, stdlib-only multi-style referencing engine built on `SourceCard` and a two-pass `StylePlugin` architecture, shipping UK Cite Them Right Harvard (`harvard_ctr`) and lazy-loaded `.docx` I/O with zero `essay_writer` imports.
- Added full **APA 7th Edition** (`apa7`) support audited against `apa.csl` across all 8 core source types (journals, books, chapters, reports, theses, webpages/blogs, newspapers/magazines, preprints/manuscripts), including lead-author initial and `et al.` collision disambiguation, verified group-author abbreviations, collapsed multi-work years, `as cited in` secondary citations, dynamic webpage retrieval dates, and [docs/referencing-apa.md](docs/referencing-apa.md).
- Integrated per-essay referencing styles across Essay Writer: automatic brief style detection (with mixed Harvard/APA choices and edition-mismatch advisories), Phase 1 confirmation, anytime pre-compile style switching with word-count transparency, style-neutral Word `.docx` rendering, and Version 2+ edited-Word re-linking supporting APA and Harvard non-page locators (`Chapter`, `Section`, `para.`, `Table`, `Figure`, timestamps) and Roman folios.
- Added the standalone **Camp Cite** MCP tool (`camp_cite`), expanding the MCP surface to 8 tools (7 writer tools plus 1 isolated reviewer tool): `styles`, `generate`, `check`, and `convert` (`harvard_ctr ↔ apa7`) with 3-tier honest verdicts (`ready` / `needs_input` / `refused`), explicit `.docx` coverage reporting, zero `[missing ...]` placeholders, "Before You Submit" checklists, surgical OpenXML conversion preserving originals, direct quotes, and Appendix sections, optional opt-in Crossref/OpenAlex lookup, and clean refusals on active Track Changes, unresolved comments, live citation-manager fields, or mixed source styles.
- Hardened referencing, licensing, and local/CI tooling: Harvard CTR same-year colliding-author disambiguation and linear-time trailing-conjunction stripping, balanced-parenthesis URL preservation (e.g. Wikipedia links), general typographic sentence/title casing rules, switch to the `AGPL-3.0-only` license, and faster CI and local gates (cached contract AST scans, `sys.monitoring` coverage, and parallel local gates).

## 0.12.1 — 2026-12-16

- Improved UK Cite Them Right Harvard referencing accuracy across sorting, author parsing, formatting, and verification: diacritic-folded and particle-demoted full author-group A–Z ordering, generational suffixes (`Jr.`, `III`), capitalized surname particles (`Van Staden`, `De Vries`), inverted full given names and natural-order editors, edited book chapters with non-italic `in ... (eds)` containers, online news day/month dates and `(Accessed: ...)`, bounded numeric editions, e-locators, Roman numeral reference page ranges (`pp. xi-xv`), UK think-tank/NGO corporate authors, double-punctuation cleanup, and `_runs.py` italicization fixes.
- Improved academic PDF folio extraction and direct-quote matching across real publisher layouts (Springer, MDPI, JSTOR, IOPscience, Cambridge Core, PLOS ONE, Nature, BMC, ACL Anthology, Copernicus, US GAO): lowercase Roman front-matter pages (`i`–`xcix`) with full range verification, constant watermark/logo rejection, cover-sheet and single-page gap recovery, tight-kerned `Page N of M` and trailing-digit/bracketed folio parsing, repeated running-header stripping on multi-page PDFs, space-after-hyphen PDF wrap fallback, and hardened punctuation-attached footnote-superscript quote matching.
- Improved UK university assignment brief and mark-scheme parsing: fixed citation-exclusion cross-clause inversion and strict word-limit scoping, added `Assessment Task`/`Essay Title`/`Prompt` and `"Critically evaluate"` prompt extraction, supported Keele notched marking criteria with prose-line guards, enabled `brief.pdf` and PDF mark-scheme discovery, and eliminated super-linear regex backtracking across brief/rubric scanners.
- Added privacy-safe, code-only gate blocker logging (`gate_blockers` events in `sequence.db`, excluded from student `<module>-provenance.json`) and surfaced read-only retry/blocker summaries in `SequenceStore.summarize_gate_blockers()`, `support.zip` (`sequence-snapshot.json`), and `vnext_health`.
- Tightened internal maintainability and verification hygiene: ratcheted the contract test pin ceiling (`MAX_PINS`) from `436` down to `53`, aligned reviewer-seat isolation wording (`read-only manuscript inspection; verdict-only writes`), refactored MCP action dispatchers into dispatch tables, and removed dead `vnext_sequence=False` branches.

## 0.12.0 — 2026-12-15

- Consolidated the server onto the sole 7-tool, single-database (`sequence.db`) architecture (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, plus physically isolated read-only `essay_review`), retired the legacy 10-stage server, and kept pre-update essay folders untouched as read-only (`legacy-format-readonly`).
- Added per-student voice profiles (`voice-profile.json`) and a 1-page Microsoft Word Micro Writing Sheet (`writing-sheet.docx`) for typing or Microsoft Word Dictate, preserving student headings, base prose, and voice ceiling across drafting and revision.
- Added completed-version auto-archiving, edited-Word and clean-clone roll-forward to Version `N+1` (Stages 1–4, default Stage 4 — Verify and revise; Stage 5 refused), and native MCP Form Elicitation popups for Stops 1, 3, and 4, roll-forward, and archived-module reopen with durable chat fallback.
- Split verification reporting into an honest two-line check (mechanical File check vs. Claim check), added paraphrased claim-to-source auditing against opened PDF excerpts, added unanchored citation notes while drafting, surfaced only genuine source disagreements before Stop 1, and added qualitative rubric examiner briefings (refusing numeric marks out of 100 or predicted grades).
- Added inbound tutor/supervisor Word margin comment extraction (`word/comments.xml`) into a Stage 4 revision checklist on roll-forward (treated as untrusted feedback), automatic V2+ native Word Track Changes copies (`<module>-track-changes-v<N-1>-to-v<N>.docx`) keeping `<module>-final.docx` clean, and read-only on-demand comparison of any two versions (`essay_compile(action="track_changes")`).
- Added first-class UK Harvard `"cited in"` secondary citations (listing only opened papers in References), a chat-only AI-Use Declaration kept out of `<module>-final.docx`, zero-LLM mechanical consistency advisories (UK/US spelling, hyphenation, undefined acronyms), and citation-safe `essay_draft(action="trim_check")`.
- Added free OpenAlex citation snowballing (`essay_research(action="snowball")`), descriptive study-quality notes, and non-blocking two-registry provenance badges (`Crossref`, `OpenAlex`, `Semantic Scholar`; offline-safe).
- Hardened security, performance, and accuracy across path/symlink confinement, SQLite integrity, ReDoS bounds, PDF/DOCX/Harvard/brief parsing, linear-time narrative author-year scanning, research downloads and resolvers, voice profiles and FSM voice anchors, and parallel local gate execution.

## 0.11.0 — 2026-12-12

- Added Antigravity App macOS plugin attachment (`--attach-antigravity`), on-demand student skill (`skills/essay-writer/SKILL.md`), zero-GitHub single-paste onboarding (`docs/antigravity-setup.md` and `README.md`), and zero-terminal update support (`essay-writer --check-update` / `--update`, which automatically refreshes `~/.gemini/config/plugins/essay-writer` when installed).
- Improved daily non-technical student UX across the Antigravity skill and native macOS search-keys dialogs (`--set-keys`): streamlined Quick Start, `Step X of 10` progress headers, chat drag-and-drop PDF/DOCX ingestion, Stage 4a paywall choices, guided cross-chat resume, 1-click Word open / Show in Finder at Stage 10, silent self-healing for internal gate refusals, and plain-language optional key dialogs.
- Added Confirm-gated portable sequence handoff (`essay_handoff`) for exporting and importing in-progress essays between Grok Bot and Antigravity App, and renamed MCP tools to underscore `essay_*` names.
- Added styled Word table rendering (`headers` and `rows` with inline citation fields, caption, and source line), bullet-list rendering (`List Bullet`), and early non-blocking referencing-style notices when a brief requests a non-Harvard style (such as APA, Chicago, MLA, IEEE, Vancouver, or OSCOLA).
- Fixed end-to-end Harvard citation, cover-spec, and Stage 9/10 gate defects: isolated 4-digit article-number promotion on opened PDFs, Unicode-hyphen initials (`J.-C.`, `W.-Q.`), corporate authors (e.g. `World Bank`), `cover page` / `justified text` / `Programme` / `Title` parsing, rubric-range percentage false contradictions (`70–100%`), canonical `source_id` recovery on critical reviews, and `ESSAY_WRITER_DEBUG=1` preview isolation.
- Hardened security boundaries across path confinement, secret redaction, PDF/DOCX parsing bounds, Confirm draft consumption, reviewer-seat isolation, and re-vendored `python-mcp-bootstrap` v0.3.1.
- Grouped `src/essay_writer/` modules into subpackages (`brief/`, `citations/`, `diagnostics/`, `install/`, `research/`, `stages/`, `word/`, `workspace/`, `specialists/`) and updated release verification and updater URLs to `4zhmv6zvj2-afk/essay-writer`.

## 0.10.0 — 2026-12-10

- Removed `mid_office_shell`, `--cursor-stage-launch`, `--install-cursor`, and `--cursor-sha256`, with no aliases. Essays already in progress stay on 0.9.25.
- A saved citation-list entry keeps a short id (`S1`, `S2`, and so on) and structured authors copied from the look-up. The id stays on that entry and is not reused. An empty author list is filled when a later save brings an author or structured names. The other stored fields stay as they are. Grok Bot and Grok Build share that save. Build covered.
- A stage command adds `--no-memory` when the program's version line is the unified 2.x build (`grok 2.` and `[unified]`). The Cursor command and the Grok Build command both get the flag. An older command is unchanged.
- A recorded stage command carries `--no-memory` once. A unified 2.x command still ends with one `--no-memory`. An older command is unchanged.
- A read-only citation report lists each year bracket and each name and year in an essay text or a Word file, and whether the current reader reads it, blocks it, or misses it. For a Word file it also says whether the reference list is alphabetical, whether same-author same-year entries lack a letter, whether a citation has no reference entry or a reference entry has no citation, and whether the file fingerprint matches the fingerprint stored for the independent review. The report does not change the file. `tools/citation_report.py` takes a file or a folder.
- The citation report reads a page locator the same way the reference check does, and it does not treat the reference list as in-text citations. Reference order includes the year. A Word file or its output folder still finds the stored review fingerprint. A path that cannot see a stored review says so, and a stored fingerprint that differs from the file is shown. A single file of another type is skipped.
- A stored review fingerprint on the citation report belongs to the sequence that owns the Word file. A sibling sequence's fingerprint is left out. A card that is not an independent review is not reported as a stored fingerprint.
- A search key in a saved file or folder name is not copied. A voided run removes a leftover that still carries that value.
- Copied text includes `.csv` files.
- A scan of the saved tree reads each file in the encoding it was written in. It does not drop undecodable bytes, and it does not read that tree as UTF-8 only.
- A BOM-less little-endian Word part declares `UTF-16LE` or `UTF-32LE`, matching the bytes that were written.
- The superseded stage-split notes are removed. The module map and the import rule stay in `ARCHITECTURE.md`. The README and the glossary no longer repeat that map.

## 0.9.25 — 2026-11-26

- The stage modules are one orchestrator, `stage_run.py`. The three save paths share one pointer commit. A card is a direct call, and an inherited-lock keep passes its flag as an argument. The injected card runner, the inherited-keep contextvar, and the boundary test are gone.
- Source pins fell from 545 to 509 during that conversion.
- Dependabot bumped the actions group (`ossf/scorecard-action` to 2.6.0 and `github/codeql-action/upload-sarif` to 4.39.4) and the python group (nine packages, including ruff 0.17.6 and pydantic 2.14.4). `uv.lock` was refreshed for the python group.
- The docs name the six stage modules that exist: `stage_run.py`, `stage_state.py`, `stage_llm.py`, `stage_context.py`, `stage_note.py`, and `stage_next.py`. `docs/testing.md` no longer freezes a pin count. Run `tools/pin_audit.py` for the current count.
- A recovery card minted while an inherited-lock keep is in flight no longer carries that keep's draft fingerprint. A later ordinary confirm of that card matches, instead of refusing as changed.

## 0.9.24 — 2026-11-26

- The student-facing README says the tool writes the first draft and the student decides. It calls the reviewer pass the independent review.
- The public workflow document says independent review instead of EQR.
- The setup ask says the host supplies the secret-card values to essay.setup.
- Code-generated student replies drop pack, shelf, door, and tool names. Builder labels map to plain words. A guard test fails when a new jargon term appears in a refuse() or say() literal.
- The finished essay keeps ordinary English: house, seat, door, pack, shelf, tip, and smoke are no longer deleted or rewritten. Only builder labels and invent guidance are cleaned, and the body is cleaned once.
- The repository ignores local .audit/, plans/, and .cursor/settings.json. Unused helpers and an unreferenced prompt manifest are gone.

## 0.9.23 — 2026-11-26

- `essay.sequence.new` does not record a guidance-only incident. The stage 1 mint is not a student save. A checklist-only stage confirm still records that refusal.
- A killed stage commit that leaves an orphan temp records one crash-recovered incident. The temp and the previous files stay.
- A published stage journal beside a commit temp replays, and the temp stays. A second load records that crash once.

## 0.9.22 — 2026-11-25

- One module writes each opt-in operator event once. `ml-events.jsonl` stores the JSON line and `debug.log` stores the rendered line of that same record. `essay-writer --debug-tail` prints those rendered lines. It does not turn debug on, does not create a file, and does not write an incident. A missing live `ml-events.jsonl` prints nothing and exits 0, including when only the rotated file is present. The rotated file is read only while the live file exists.
- A `guidance-only` incident line is severity `error` and disposition `refuse`. The look was only the checklist. That row is expected friction. It is not a product fault and it is not a harness fault. `query`, `title`, `reason`, and `stderr` stay on the opt-in record. `incident.jsonl` stays content-free, and `support.zip` still leaves the opt-in files out.
- A new `state.json` writer key fails the known-key check. The set still keeps keys older files store, so an unknown field on load records the same incident. Each `open_url` call passes its own resolve clock, so two fetches do not share one module clock. HTTP errors and response statuses take the same retry, give-up, or keep decision, and a read tries three times. Source pins that repeat a result the tests already observe are gone.
- The release tag is read from `pyproject.toml`. `ReleasePin` carries that tag. A pin of the tip version in tests or tools fails the scan, for any tip. Tests that are not release history use a fake version.
- Release acceptance checks a published install outside CI. Pilot triage summarizes incident metadata and does not print essay text or paths.

## 0.9.21 — 2026-11-25

- An installed wheel loads the mid-status tip sheet and the Harvard handbook from package data. A checkout docs copy stays for humans; the packaged bytes must match. Land-SHA lookup stays on the package or a real checkout, not a site-packages parent path.
- A pull request runs the macOS suite only when the diff touches a macOS-sensitive path. Main still runs it every time.
- A pull request builds the shipped artifacts when the diff adds or deletes a file, or touches the packaging files, the docs, or the prompts. Main and a release still build them every time.
- A pull request that only changes documentation runs the docs checks and the docs-truth tests. It skips the full suite, the coverage run, the macOS suite, and the shipped-artifacts job. Main does not.

## 0.9.20 — 2026-11-25

- Contract pins fell from 727 to 545. The three heaviest files were the operator log, the stage launch, and the finished Word file. CI prints the 25 slowest tests. The quarantine list is empty.
- The refusal table names files, and the test owns the codes. The shell's one ask is a prompt and host contract. Parsing the smaller questions stays code.
- The runbook says how to check a release in five minutes, what to ask a student for, and how a bad immutable release is superseded by a new patch. The old assets stay.
- A student install records one metadata line for a refusal, an unhandled exception, and a fallback, even when debug is off. The line stores a stable code and, for an exception, the class. It does not store essay text. `incident.jsonl` is mode 0600 and rotates to `incident.jsonl.1`. `essay.debug.wipe` removes both. `essay-writer --support-bundle` writes `support.zip`.
- A debug export replaces the value of every secret name, including a password, a token, and an API key. The name stays. The value is not in the zip.
- A look-up that times out, is rate limited, or gets a server error is tried up to three times. A write is tried once. A failed read names the next step and does not leave a partial file.
- A sequence saved by 0.9.14, 0.9.18, or 0.9.19 still loads. An unknown field is kept. A missing field is filled in memory. A damaged state file stays the existing refusal. The load does not rewrite the file, and each of those cases is recorded.
- A new saved file is published as 0644. A file that already exists keeps its mode. A path inside the code checkout is refused, except the host attach files and the upgrade re-read marker the installer writes. A fallback writes one metadata line to incident.jsonl. A damaged incident line or stage pointer does not stop the student. A refused checkout path does not leave a new directory. A mid-run status write and a setup record inside the checkout return a reply instead of a tool error. An encourage answer that cannot be saved asks the same question again. A refusal names the next step.
- A saved file is replaced as a whole. A crash before the rename leaves the previous file. Sequence state is written before its pointer, and the next load finishes a stage pair whose pointer did not land.

## 0.9.19 — 2026-11-24

- Captured live-test text is replaced with a synthetic essay of the same shape. A tree scan fails if that module code or that fishery opening returns.
- Cleanup refuses a run directory that is inside the evidence directory or that contains it.
- Cleanup deletes a run directory only when this script created it. The directory must carry the marker written at launch, and it must be `/tmp/essay-verify-*` or the directory passed with `--run-dir`. A shared parent, a pre-existing directory, and a missing marker stay in place.
- Cleanup stops the server process id stored at launch when that process is still `essay_writer`. The process list includes session leaders and the full command. It does not read `/proc`.
- The verify script installs from `requirements-runtime.txt` with `--require-hashes`. Evidence defaults to `/tmp/essay-verify-evidence`, and `ESSAY_WRITER_EVIDENCE` still overrides that path. The dependency folder is checked even when it does not exist yet.
- Doctor fails unless `essay.health` is alive and the doors `essay.dig`, `essay.health`, `essay.research.full`, and `essay.pack.render_word` are mounted. The expected version is the installed package version.
- Research sources keep the id the product stored or minted. The verify script does not rewrite them to `src-n`.
- CI compiles the verify script and Ruff checks it.
- A stage 6 pass is recorded after the first-draft Word file is written from the saved draft. A failed write returns that error and leaves the pass unrecorded. A later reading of the pass requires the same saved draft text.
- A review counts when the markdown already has the structural marker and names the paper. A file that only names the paper does not count. A missing review is the citation line only, and a supplied note is saved as supplied. Neither gains the marker, and a student Word file does not gain it.
- Stripping a citation reports each span it removed. A sentence that loses its subject or its name at that span is not a finished first draft, including when stage 5 strips that cite. The draft is refused, not stored, and no Word file is written. A readable phrase such as a can-do attitude still passes.
- A short first draft stores only the student's text and gathered source text. When gathered claims cannot reach the word band, the draft is refused on the existing shortfall path.
- Student review text, findings text, and the comments Word file drop the model-metadata line and a line that is only the structural marker. A quoted model name stays. The stored markdown that the critical-note check reads keeps the marker.
- The Word cover drops the opening paragraph once. A short section heading stays. A heading longer than 255 characters is that opening paragraph. The document title uses the short title on the first-draft Word file, then the assessment id, then the file name without .docx. A pack title stays on the cover and is not that property. The opening is never the title. The title is at most 255 characters.
- Italic titles are checked on the Word file stage 10 writes, including a review subtitle. A source the check is given and cannot line up is recorded as a miss. A gathered source the finished file does not cite and does not list is not that miss.
- The remaining stage next sentences from the body builder and the stage runner are stored by the stage next module. A helper that only forwarded a sentence is gone.
- One draft ask loads the brief once. The basics opening in that ask reuses the same load.
- A stage 10 build that cannot see the Mac folder remembers that reason. A later confirm of the same build still says the folder is not on this computer.
- The sdist ships `.githooks/pre-push`, so the local push hook is in the extracted tree.
- The sdist ships `.cursor/skills/**`, so the verify-skill checks pass from the extracted tarball.
- A printed source range uses its low end. "Up to N sources" is a cap, not a floor. A stated source count beside a word count stays the floor.
- A silent brief cites at least ceil(words / 1000 * 8) works and at most 12 per 1,000 words. A stated count above that cap raises the cap. The rate is not added to the stated count.
- One work counts once across a DOI record and a no-DOI record. Two works that share a title and a year and name different authors stay two. Uploaded files do not meet the official floor. The gather reports both counts.
- When the OpenAlex page budget stops a gather, the note names the found count, the floor, and that budget, and it either saves the OpenAlex cursor or says that no more official pages are available.
- An empty gather does not write a sourced essay when no source record and no citation entry exist, including when dig-card.json is absent. Stage 4b, stage 5, and stage 10 wait.
- The shell asks once before the gather and passes up to three smaller questions. The gather reads that list once and does not ask again.
- A kept PDF whose hit has no DOI still keeps the author, year, and title the look-up returned. The match uses the URL or the locator, or the title with the author. A title alone does not match. A DOI on that hit is kept too.
- A source id is stored on first sight. A later DOI, author, or title does not mint a new one. A very long title is hashed so the filename stays short. A supplied id is kept only when its shape is safe.
- Two works that share a title stay two entries, two notes, and two source records. A citation matches a source id exactly, or the stored short form when the id is absent. A stored conflict is named, and that citation is not used.
- The download shortlist keeps the works that best fit the saved plan. A tie keeps the earlier work. A draft plan is not a saved plan, so nothing is downloaded until the plan is saved. The essay question still comes first when both are missing.
- A gather with no confirmed question asks for the question and does not search.
- A gathered sentence keeps the citation-list short form when that source is listed. When it is not, the short form comes from the stored author and year, including the stored look-up record. A source with no stored author or year is not appended.
- A remembered author, year, title, or DOI is kept only when it matches the claimed value. A different claimed value refuses the source.
- A first draft that misses the named parts is refused for those parts before the word band is checked. A note that already names those parts is not refused for the word band.

## 0.9.18 — 2026-11-23

- Each stored work has one unique source id that does not change when the list is rebuilt. The opened file, the research note, and the citation-list entry share that id. Matching and look-up use that id, not a short in-text form.
- The finished essay cites at least the locked floor and at most the locked cap, and only relevant works.
- After research, the download step first drops works that are not relevant, then selects from the rest the ones that fit the plan, and only that shortlist is the download set, which must not exceed the essay cite maximum of 12 distinct works per 1,000 words.
- If the essay question is not confirmed, or the plan is not saved, the download step does not fetch the full list of gathered works. The student goes back to confirm the essay question, or to finish the plan when the question is already confirmed. When both are missing, the essay question comes first. Nothing is downloaded, and the student is not given that full list to fetch by hand. The gathered list can stay on file. When both are present, the shorter download set is unchanged.
- A saved Harvard reference keeps the journal or the full work title italic, including a long author list, a review-style title, and a management-plan title.
- A first review refusal does not end the job: the writer can amend and be reviewed again at each review gate on the path, and the last step stays closed while that review is still open. After a fair review pass, the last step writes a new final Word file.
- The citation list keeps the print fields the Harvard line was made from.
- Cursor and Grok Build follow the same rules. Build covered.
- 0.9.18 ships the wheel, the sdist, and `SHA256SUMS`, and does not include Sigstore bundles or build-provenance attestations.

## 0.9.17 — 2026-11-23

- A stated source count is the floor. When the assignment is silent, the floor is eight sources for each 1,000 words of the stated length, rounded up. After the essay question is confirmed, the shell asks once before the gather and passes up to three smaller questions on the same tool field, `smallerQuestions`, before the first catalog call. A missing or unusable reply searches only the confirmed question. Each question keeps its own result. OpenAlex follows its next-page cursor, and Consensus turns the page only when the stored plan allows it. Unpaywall stays a DOI fill. Crossref stays an exact-title fill. The citation list is still written at the end of stage 4b. A further official page blocks that list and the draft while the floor is unmet. An honest short gather writes the list and names the found count. An empty gather does not write a sourced essay. A refused lookup leaves the gather unfinished. Cursor and Grok Build call the same gather, the same smaller questions, the same citation list, and the same pack gate. Build covered.
- 0.9.17 ships the wheel, the sdist, and `SHA256SUMS`, and does not include Sigstore bundles or build-provenance attestations.

## 0.9.16 — 2026-11-23

- Stage 10 treats an in-text citation as covered when it matches a short form stored on the citation list and that entry already has its Harvard line, including when the line names many authors and the year sits far from the first surname. A citation that is not on the list is still refused. A stored short form with no reference line is still refused. A failed last step is not stored, does not write a final Word file, and does not replace a final Word file or a first-draft Word file that is already saved. An author name that differs only by a hyphen character still matches. The findings Word file a student opens uses the heading Overall judgement. Cursor and Grok Build follow the same close and the same student-facing wording. Build covered.
- A research note whose first line leaves out the year stays usable when the stored source id, DOI, author, year, and title already match across the opened source, the research note, and the citation list, including when the DOI contains a four-digit number such as 1371. The research note keeps its own copy of those details, separate from the citation list, and the opened source keeps its own copy. A detail still missing on the note is a gap, filled from the opened source when that source already has it, and is not read from the note heading. A newer uploaded file refreshes the opened source, the research note, and the citation list together. A difference in the note heading is not a disagreement. When those stored details disagree, that conflict is named and the citation is not used. The opened file, the note, and the list entry share one source id. An in-text citation uses the short form stored on the list. A citation that is not on the list is still left out. A review is not refused because the draft contains e.g. or the fragment g. A full sentence copied from an opened paper without quotation marks is still refused, and that refusal does not write the first-draft Word file. Cursor and Grok Build follow these same rules. Build covered.
- The workflow and the composed instructions say the note a student opens does not name a model. The table of which model each stage uses stays.
- A source review a student opens does not name a model. The Word file and the saved review note leave that line out. Annotation, the download list, the first-draft Word file, the final Word file, and the lines a student reads stay free of a model name and of internal labels.
- Stage 5 does not save a first draft as finished, and does not write the first-draft Word file, when citation handling leaves a sentence with the author name missing. An intact saved draft is unchanged. Official look-up author, year, title, and DOI still stay when a PDF is kept or only an abstract is saved.
- Stage 10 treats one author name as the same person when the only difference is the hyphen, and it writes the final Word file. A reference line that is really missing is still refused, and a failed last step does not replace a final Word file that is already saved.
- Cursor and Grok Build follow these same rules. Build covered.
- After the reviewer records a pass against an intact saved first draft, the first-draft Word file is written from that saved text. The writer cannot record that pass. A broken or unsaved draft does not produce the file, and the file is not written before the pass is recorded. Cursor and Grok Build follow this same path. Build covered.
- When a look-up returns an author, a year, a title, or a DOI and a full PDF is kept, those details stay on the source used for the draft. A detail the look-up did not return stays blank. An author is not invented from the PDF. If a citation check removes a name and year and the sentence is no longer readable, that text is not saved as the finished first draft, the step does not move on, and the word count is not treated as a finished draft. A first-draft Word file is written only from intact saved text, and only after the independent review is clear. The writer does not mark that review clear.
- When a look-up returns an author, a year, a title, or a DOI and only an abstract is saved, those details stay on the source. A detail the look-up did not return stays blank. The saved abstract prints a kept name and year. A later first draft can cite that source when the author and year were kept. A first draft below the brief's minimum is still not saved.
- A saved look-up also keeps the other bibliographic fields the official OpenAlex, Consensus, or Unpaywall response already included, including when only an abstract is saved. A field that response did not include stays blank. A file is fetched only from an official OpenAlex or Unpaywall PDF or open-access URL, and it is kept only when it is a real PDF. OpenAlex requests use `per_page` and do not send `mailto`. A contact email stays required for Unpaywall only.
- The internal referencing note says Plymouth Cite Them Right is Harvard referencing, in `docs/referencing-harvard.md` and the agent prompt generated from it. A missing Plymouth switch is not a product gap. The wording stays internal: no student chat or screen copy changes, and the Word file does not announce the referencing method.
- When the brief states a word band, stage 5 writes the first draft inside that band. A first draft below the minimum is not saved and is not shown as the finished first draft.
- The Word document title uses the short title already stored on the first-draft Word file; when that file has no short title, it uses the assessment id, or the file name without `.docx`. The title stays within Word's 255-character limit, and the opening paragraph is not used as the title, so a long opening paragraph no longer stops the final file from being written. Cursor and Grok Build share this title rule. Build covered.
- The Stage 10 final Word file has the short title as the cover line once, with the opening paragraph once underneath it. The opening no longer appears above the cover, and the essay wording is unchanged. Cursor and Grok Build share this body rule. Build covered.
- 0.9.16 ships the wheel, the sdist, and `SHA256SUMS`, and does not include Sigstore bundles or build-provenance attestations.

## 0.9.15 — 2026-11-22

- The stage "what happens next" sentence is stored by one module. The stage reply, hold, landing, and finish paths no longer assign it. Dig, shelf, setup, intake, review, and projects still write their own next sentence. The words a person reads are still cleaned the same way on every door.
- A draft reads the brief once for the Basics pass. The reply and the guidance inside that build reuse those three lines. A save that misses the pass reads the brief on its own, leaves the student's note unchanged, and stage 5 still skips that refusal.
- The finished Word file is built once on the stage 10 save, before that step is marked saved. Page-number and reference checks run on that one build, then those bytes are saved and copied to the final-named file and, when the student's folder is on this computer, to that folder. A failed check leaves the previous files and leaves stage 10 unsaved. Earlier Word steps may update the working file and do not write the final-named file. The references confirm stays the submit file the independent review reads, and the one specialist look-up stays there. A successful build is remembered whether or not the student's folder is on this computer. Cursor CLI and Grok Build follow this same path. Build covered.
- The setup ask is written once in the shared setup block. Both host setup prompts point at that block by token, and the front-office briefing and the first-run text carry the same words, so the student still has one setup door.
- Install, update, and attach read health the same way: one short "did health pass?" answer beside the official door. The install write stays on its own path and is never combined with that check.
- 0.9.15 ships the wheel, the sdist, and `SHA256SUMS`, and does not include Sigstore bundles or build-provenance attestations.

## 0.9.14 — 2026-11-18

- The release check now fails when `uv.lock` names a project version older than `pyproject.toml`. The suite reads the version from the package instead of hardcoding it, and a test fails when the README artifact names are stale.
- README, ARCHITECTURE, and the glossary describe the reviewer seat and the full stage order. The operator log lists the environment overrides.
- `opentelemetry-api` moves to 1.45.2 in `uv.lock`, which clears GHSA-mf5v-w3w3-f6cg, a denial of service in traceparent parsing. The lock also catches up to the project version its sdist entry had fallen behind.
- The update-lock change is formatted to the repository's ruff style. No behaviour changes.

## 0.9.13 — 2026-11-18

- Craft voice adds four short prose-habit rules (dashes, staged run-ups, decorated formatting, model knowledge guesses), written in-house from patterns in [blader/humanizer](https://github.com/blader/humanizer) (MIT). They ride the existing stage rules; there is no rewrite pass and no detector chase. `edit_recheck` also keeps names, numbers, dates, quotes, and citations unchanged.
- The releases-feed fallback reads the first Atom entry's alternate link and accepts only a plain `X.Y.Z` tag at the end of that path. A note that names another tag cannot choose the version, and a prerelease such as `v0.9.12-rc1` is ignored.
- `--update` downloads a release asset only over https from `github.com`, `release-assets.githubusercontent.com`, or `objects.githubusercontent.com`. It verifies SHA-256, not the Sigstore signature.
- Crossref, when no year or author was gathered, accepts a row only when exactly one returned row has that exact title. Several exact titles, or none, are a miss. A gathered year or author still checks every row and still asks for journal articles.
- `safe_url` connects to an address that passed validation and sends the original hostname as TLS SNI and the HTTP Host header. A trusted fake-IP address is still reached that way.
- `--update` takes a process-wide lock around the install. A second update while one is running reports that another update is already running, and the lock is released on every path.
- A dig refusal card tells the student that the host resolves to a non-public address and does not include the resolved address. The address, and the fake-IP hint, stay in the operator log. The hint may still name `198.18.0.0/15`.

## 0.9.12 — 2026-11-18

- `ESSAY_WRITER_TRUSTED_EGRESS` accepts only subnets of `198.18.0.0/15`. One invalid or out-of-range token disables the opt-in. A proxy that uses another range is not supported.
- OpenAlex applies the same gathered year and author check as Crossref, so a same-title row Crossref refused does not become the citation. The Crossref `select` list includes `article-number`. A resolver HTTP error is a miss.
- An environment-only Consensus key is no longer described as a search that will not run. The setup reply still reports only a key this call passed or stored.
- A failed `--update` or upload install says when the requirements or package step already changed the environment and was not rolled back. `SHA256SUMS` entries must be 64 hex digits, and two different hashes for one name refuse the update. `--update` checks SHA-256; the Sigstore signature stays a manual check.

## 0.9.11 — 2026-11-18

- `safe_url` accepts an operator-trusted egress range through `ESSAY_WRITER_TRUSTED_EGRESS` (environment or the setup secrets file), as a comma-separated list of CIDRs. A host whose proxy resolves every external name to a fake-IP range such as `198.18.0.0/15` can opt in; every other address check stays. The refusal message names the setting when the blocked address is in that range.

## 0.9.10 — 2026-11-18

- `essay-writer --check-update` and `--update` fall back to the public GitHub releases feed when the REST API is blocked or rate-limited. The tag comes from the feed and the sdist/`SHA256SUMS` URLs are built from it, so an update no longer depends on `api.github.com`.

## 0.9.9 — 2026-11-18

- `essay.health` reports `unpaywall.email_present` as a boolean, beside `consensus.key_present` and `openalex.key_present`. The update path does not ask for keys; one health call now shows whether all three are stored, without echoing any value.

## 0.9.8 — 2026-11-17

- Crossref enrichment follows the documented REST API guidance: the stored Unpaywall email goes with each request as the polite-pool `mailto`, the query asks for five rows with a `select` field list, and a row is accepted when its title matches and any gathered year or author also matches. With a year or author the query filters to `type:journal-article`, so "Faculty Opinions recommendation" datasets no longer crowd out the work. OpenAlex requests send the same contact email. Without a year or author, the resolver still reads only the first row.

## 0.9.7 — 2026-11-17

- `essay-writer --install-upload` finds the project root inside the zip itself. An install folder that already held an older copy used to make the installer pip install that older tree and still report success; the update now installs the uploaded copy, and a fresh interpreter must report the uploaded version before the result says `ok`.
- `essay.setup` counts the secrets already stored in `setup.secrets.json` when it decides what is skipped. A later setup that adds only the OpenAlex key no longer warns that the stored Consensus key and Unpaywall email will not run, and the reply reports the secrets that are present.
- The setup preview again names the Consensus key when it exists only in the environment, matching what `essay.dig` uses. Setup still warns about, records, and reports only the passed or stored key.

## 0.9.6 — 2026-11-17

Free look-ups that the app could not make were reported as empty results, and every HTTPS call failed on a Python build with no CA bundle of its own.

- `safe_url` now builds its HTTPS context from `certifi` when it is installed, then from `SSL_CERT_FILE`, then from the macOS, Red Hat, or Debian CA bundle. A python.org framework build with no `Install Certificates.command` used to fail every OpenAlex, Consensus, Unpaywall, and PDF request with `CERTIFICATE_VERIFY_FAILED`; both look-ups then looked dead.
- A refused look-up keeps its HTTP status and reason on the dig card instead of becoming "no hits". An invalid Consensus key, a spent plan, an OpenAlex rate limit, or a blocked network now appears on `dig-card.md`, in the reply as `lookup_note`, and as `refused` on the card. `invent-forbid` is unchanged.
- OpenAlex accepts a key from `OPENALEX_API_KEY` (environment or stored setup secret). Keyless calls share a small daily budget with everyone on the same network address, and OpenAlex rate-limits them under load; mailto no longer raises that budget. `essay.health` reports `openalex.key_present`.
- Ordinary setup collects that OpenAlex key on the same secret card as the Consensus key and the Unpaywall email. `essay.setup` binds it by SHA-256, stores it as `OPENALEX_API_KEY`, and names the shared budget when the key is skipped. A later setup that omits it keeps a key already stored.
- Debug export redacts `OPENALEX_API_KEY` values and `api_key=` query values.
- The public tree ships `FIRST-RUN.txt` as the only setup manual. `FRIEND-PROMPT.txt` is no longer tracked, packaged, or copied into a release; it remains a local-only email prompt outside the public repo.
- New `essay-writer --check-update` reads the newest GitHub release, and `essay-writer --update` verifies the release source archive against `SHA256SUMS` and upgrades the installed package in place. The essay tree, setup record, stored keys, and remembered Mac folder are not touched, and the setup cards are not shown again. A git checkout is refused unless `--force` is given.
- A later `essay.setup` keeps the secrets it was not given. Before, confirming with only a key dropped the stored Unpaywall email and the remembered Mac handoff folder, and confirming with only the email dropped the key. The stored secrets file is merged, and the setup record reports the secrets that are actually on disk.

## 0.9.4 — 2026-11-15

Student docs, the final-folder scheme, mark-fit notes, the unmounted-Mac line, the prompt-density pass, and the mid-office session-token fix.

- The README and `docs/GLOSSARY.md` explain the words a student meets, and the README walks a student through the run: the ten stages, where the student confirms, the stage 5 save, and the folder the tool returns.
- Stage 10 names the folder `final_place` returns. `Documents/<project>-10/` stays the fallback when no Mac handoff is configured. A findings note under a mounted Mac folder is spoken from that folder, and a copy also lands in the sequence folder with the final Word. Existing files are not moved.
- When the Mac folder is not available, the chat says so in student words: the file stays in the chat and on this sequence, and the student can ask the operator to set it up or copy the file. The four-way card, the sign-in card, and FIRST-RUN.txt are unchanged.
- Mark-fit notes still read section names and weights only. A grade band is never a section weight, including a range such as `Distinction 70-79%`. A reflective diary and a brief with no weights stay silent.
- Front-office paragraphs and the long stage bullets are one sentence or one rule per line. Every clause stays. “The essay is balanced” is glossed as weighing both sides, without repeating the shared opposing-views sentence. “A thin edit” in the stage rules is glossed as a small wording change. The reopen rule stays. `review/eqr.md`, `install/operator.md`, `status/mid.md`, `seats/write.md`, `voice.md`, and the Harvard page are unchanged.
- A mid-office reader can close only the session it started. Each session has its own token, captured before the reader thread starts. A later session under the same sequence id keeps a new token and is left alone, including after a reset in the same folder and after the run folder moves. A direct finish still closes with no token, and a stage-5 draft that closes its own job still records the child exit code. This stops a late reader from clearing the next session and replacing the stage-7 Confirm line with the wait line.

## 0.9.3 — 2026-11-15

Brief gap lines, stored answers, cover rules, stage titles, helpful-friend voice, answer-field replies, the mid-office reader-log fix, Apache 2.0, author metadata, and CI fixes.

- The chat sounds like a helpful friend. Stage 6 still leaves the edit with the student, and it says the next step asks questions and edits from the answers.
- After a save, the next stage's card appears only when that stage is drafted with
  the student's own text. A guidance-only draft is refused and writes no look.
  Both waiting fields stay clear until a real draft. A typed yes still saves only
  the waiting stage when the host sends no card fields. A typed yes does not
  delete a module.
- Student chat keeps ordinary English, including confirm, pack, and the names
  Cursor, Grok Build, and Grok Bot. Word files still drop those labels. Save
  lines say to choose Confirm or to say yes. A missing file-work app is named,
  and the essay so far stays safe. The typed-yes stage rule is stated once, and
  it never saves a later stage.
- Research summary and full research drafts carry no card, so their student line
  is "Say yes to keep this step." The dig draft keeps its card and its
  "Choose Confirm to keep this step." line. The copy tests assert the two lines
  separately.
- The host sheet and the `essay.pack.validate` description say the host sets
  `word_count_acknowledged` only after the student accepts the stated length. The
  student word-band line is unchanged, and the flag stays out of the student
  `next` and `reason`.
- The leftover free-alternative reply keeps "Nothing was fetched." and drops
  "Do not invent an address." The delete sentence in the generated bot docs, the
  template, and `briefing.md` now starts with a capital A.
- The spoken Basics pass stops calling a brief silent when its own prose still
  shows a format word, a task verb, or a question mark. Those lines now say
  "I could not read a format from this brief." and "I could not read the
  assignment question from this brief." A brief that carries none of those
  signals keeps "the brief does not name one". A mark scheme that lists
  percentage weights without a band says "The brief lists percentage weights,
  not grade bands." No band is invented, and the brief file is not rewritten.
  A brief that prints its weights under `Section weights:` rather than under a
  mark scheme heading is read the same way, so a percentage table with no band
  gets that sentence too. A mark scheme heading with nothing under it is not
  filled from later prose, so that brief keeps "No mark scheme is on this
  module." A `Section weights:` heading with no table is not read from the
  labelled field or prose below it either. Only a table row, a weight row, or a
  column header opens that block, so `Word count: …10%` under an empty weights
  heading keeps "No mark scheme is on this module."
- An obvious cue fills a format or a question the brief left empty. "Individual
  report", "reflective diary", and "essay" or "report" used as the assignment
  type set the format, including a heading line that opens with the type, such
  as "Individual report, 2,000 words, due 12 December 2026." One task sentence,
  or one question that ends with a question mark, sets the question, and a
  mark-scheme bullet is not that question. If two assignment types both match,
  the format stays empty. A mention is not the assignment type, so "Write an
  essay on the annual report of one named firm" is an essay, and a later line
  that only mentions an individual report does not set one. A refusal in the
  same sentence is not the assignment type either: not, never, no, cannot,
  can't, don't, doesn't, and won't count, in either apostrophe form, so "Do not
  write a reflective diary" and "Don't write an essay" set no format while a
  later clear cue still fills. A labelled Genre, Format, Question, Task,
  assignment ask, or Title line still wins, and a word count that already
  parses stays as it is. The brief file is not rewritten, no remembered answer
  is stored, and the combined stage title stays when the brief still has no
  Genre or Format label.
- A format or question the brief leaves empty can be answered once in the
  chat. The answer is stored beside the brief, and the brief file is not
  rewritten. A later sequence of the same module sees that answer. An empty
  answer clears the stored field.
- The Word cover prints a programme row only when the brief asks for it.
  A real stored title is the first visible line, and a placeholder is left
  off. The conclusion stays noted or open on the pack. Chat says that in one
  sentence when Word is written. Neither sentence is printed on the cover.
- Until the genre is known, stages 2 and 3 use Establish the focus and Write
  the plan, and stage 10 is Finish the Word file. The opening card names the
  first-full-draft exception: the student decides when each other stage is
  saved, and the first full draft is saved when it is written. Word metadata
  uses a real stored title. A Draft placeholder is not the document title.
- A mid-office reader that is still finishing after the run folder moves stays
  on the folder that started it. The exit line is written there, and the open
  session is closed there first, so the new folder does not get that log,
  sequence directory, session file, or spoken stop line.
- The licence is the Apache License, Version 2.0. `LICENSE` carries the
  Apache text with `Copyright 2026 4zhmv6zvj2-afk` on the appendix line,
  `pyproject.toml` declares `license = "Apache-2.0"` with
  `license-files = ["LICENSE"]`. It does not declare a `License ::` classifier,
  because setuptools 84 rejects that classifier beside a PEP 639 licence
  expression. The README badge and License section name Apache 2.0. Licence and
  metadata only: no product behaviour changes, and no NOTICE file is added.
- `pyproject.toml` names the package author and maintainer: `authors` and
  `maintainers` are both the one record `{ name = "Ron", email =
  "4zhmv6zvj2-afk@users.noreply.github.com" }`. Author and maintainer metadata
  only: the licence stays Apache 2.0, and no other metadata moves.
- A stage 7 draft still asks its questions when a mid step starts in the same
  turn. The reply says the draft question line, including "If the draft is fine
  as it is, say all fine.", and is not only the wait line. The wait line still
  appears while a step is actually running on a stage that is not showing that
  ask, and a stage 7 reply with no card says the wait line. Skipping the questions is still
  refused, and all fine still opens Confirm without saving until Confirm is
  pressed.
- An unmapped brief still prints the title-page rows it asks for. A programme
  or registration ask stays on the Word cover; the cover does not stop at the
  title. A programme-name ask is not a student name, so the cover does not
  print a blank Name line unless the brief asks for the student's name.
  "Name of the programme" and "programme's name" are programme asks too.
- A format or question answer is stored on a draft. A confirm that sends an
  answer field still has to be a real look; guidance alone does not save the
  stage. The reply says whether the answer was stored, cleared, or left
  unused. An empty answer on a fresh brief, or a format that is not essay,
  report, or reflective diary, does not say it was stored. A call that sends
  both fields and stores one while clearing or leaving the other unused names
  each field. A field that was not sent stays on the single line.
- The answer file beside the brief is read and written only when it is a
  regular file in a real folder. A symlink is not followed, and neither is a
  linked folder that would hold the file.
- Ruff format is clean across the test files the format check reads. The author
  address scan ignores generated egg-info, so the sdist suite does not treat
  PKG-INFO as product code.

## 0.9.2 — 2026-11-13

Setup defaults, damaged-record handling, final-Word safety, and dependency updates.

- Setup secrets and the file-work choice load from the record beside the chosen app.
  A missing choice stays Cursor; an unknown choice fails clearly. Backup and archive
  drives are refused as save folders, and those drive names stay out of student chat.
- The plagiarism scan and source gathering use one text rule: invalid text is
  refused, valid UTF-8/BOM/UTF-16 is kept, and no replaced copy continues. The word
  band and section budgets share one citation-word rule while keeping a tighter
  pack maximum.
- Inherited locks stay pending until a save actually stores. A damaged confirm
  record or state file stops the tool, says so, and is not applied.
- After the last stage is saved, a missing final Word file is not written again;
  the tool says it is missing. An unmounted Documents reply stays unmounted. A web
  link in rules or a longer instruction is not treated as a remote launch; real
  remote targets and cloud flags are still refused.
- Dependencies: cosign-installer v4.1.3, codeql upload-sarif v4.39.3, ruff 0.17.4,
  click 8.5.1, pydantic 2.14.3, pydantic-core 2.50.4, sse-starlette 3.7.0. The
  hash-pinned CI set and `uv.lock` are updated together; the build set is unchanged.

## 0.9.1 — 2026-11-12

Maintenance patch: one draft-ordering fix and the architecture and test cleanup behind it.

- Two saves can share one whole-second timestamp and one file-clock tick. The later
  draft now wins on a monotonic write-order stamp; the fingerprint is unchanged.
- The stage runner is split into `stage_confirm.py`, `stage_body.py`,
  `stage_note.py`, and `stage_hold.py`. `stage_track.py` falls from 1,115 to 463
  lines. Behaviour, the confirm gate, and the public tool contract stay the same.
- A static import-graph guard keeps the load graph acyclic: 28 cycle-breaking
  deferred pairs and 46 direct mutual pairs.
- Thirty-one brittle source-text pins are replaced by behavioural checks:
  `getsource` call sites fall from 222 to 191.
- No prompt, tool-schema, or student-facing wording changes.

## 0.9.0 — 2026-11-11

Student-facing lines for the opening, four redirects, and stages 6 and 7.

- The opening says the approved first-turn card in those words before the three choices.
- A short ask for one of the four blocked turns gets that approved reply and does not save.
- Stage 6 says the approved lead-in once, then the shipped short read list. That read list is unchanged.
- Stage 7 says the approved student line before the questions. The shared stage 7 rules stay.
- Cursor and Grok Build read the same stage rules, including those two student lines.

## 0.8.2 — 2026-11-11

Formatting and gate-only patch. No runtime behaviour change; every Python file
is AST-identical to 0.8.1.

- Apply `ruff format` to `src`, `tests`, and `tools` (223 files: 217 Python plus
  the CI workflow, pre-commit hook, README, CONTRIBUTING, docs/testing, and
  pyproject). The vendored bootstrap is excluded from formatting and remains
  byte-identical; `ruff check` still lints it.
- Add `ruff format --check --force-exclude src tests tools` beside the existing
  `ruff check` in CI, the local gates, the pre-commit hook, and the testing docs.
- No prompt, catalogue, wording, architecture, dependency, or behaviour changes
  in this release.

## 0.8.1 — 2026-11-11

Prompt catalogue trim, with the release version guard and the omitted-checksum note.

- The release job checks that the tag, `pyproject.toml`, and the newest changelog
  heading agree before it builds, signs, or uploads anything. A `SHA256SUMS`
  file that is present but has no entry for the zip is reported as omitted, the
  install stays unverified, and the README and SECURITY notes describe that case.
- Door descriptions keep the contract. Duplicated stage rules are one copy,
  stages 6 and 7 tell the same story on both launch paths, and the shared rules
  are mirrored into the generated helper. The assembled prompt measures 24,365
  tokens and the 24 door descriptions measure 14,295 characters. The caps stay
  33,600 assembled tokens, 1,200 characters per door, and 24,000 for the catalogue.
- Unused public helpers are removed. The same paragraphs still reach the
  instructions and both setup prompts from the prompt files. Cursor still reads
  `CURSOR_SETUP_PROMPT`. Grok Build still reads `SETUP_PROMPT`.
- Four source pins that matched only a function name, a `def` line, or any
  function with source now point at the call they were meant to check.

## 0.8.0 — 2026-11-11

Structural cleanup round: one sentence splitter, one JSON record store, a real stage boundary, a single-sourced prompt bundle, module splits, and hygiene hardening.

Infrastructure:
- A single `textutil.sentences` splitter serves gates, brief_checks, cite_fit and
  stage7. Gates no longer silently drops sentences shorter than eight words; the
  EQR claim check scans the body before the reference list, so a bibliography
  line is not reported as copied prose. A single `textutil.content_words`
  extractor serves the assignment and cite-fit checks.
- A single `records.py` helper (tolerant read, repo-write guard, writer-unique
  temp file and atomic replace) replaces the hand-rolled JSON stores; each store
  keeps its own defaults and validation.
- New tests pin cross-module sentence segmentation, the short-sentence gate
  regression, and record concurrency/tolerant reads.

Stage boundary:
- `stage_track` is the orchestrator only: the 99-name re-export shim and the
  `_MINTING` contextvar recursion are gone. The state, landing and reply layers
  no longer import the orchestrator; the next-card mint and inherited-lock
  confirm arrive as injected `CardRun` callbacks. A guard test holds the
  boundary, and ARCHITECTURE.md describes the real layering.

Prompt bundle:
- `craft/voice.md` is the single rendered source for the shared voice/craft
  rules; stages 5-8 render it once. Precedence (brief > rubric/mark scheme >
  shared rules) and four repeated non-craft rules moved to one shared source,
  and 14 duplicate bullets were removed. The dead research seat and dead
  writing_basics re-exports were deleted. Prompt files are down about 31%, the
  helper doc about 34%, and the snapshot about 12.5%; new tests cap the
  assembled instructions plus door descriptions and fail on new duplicated
  long lines.

Module splits and adapter:
- `first_run.py` (2,141 lines) is split into `first_run_common`,
  `first_run_install`, `first_run_host`, `first_run_mac` and `first_run_cli`
  behind a thin facade. `late_chain.write_stage10` and
  `stage_track._build_stage_body` are split into named steps, and the stage-7
  skip probe is one predicate.
- MCP adapter tests pin the 24 typed tool schemas, the private call-path
  touchpoint, and active host-line replacement. Production asserts became
  explicit raises; a `py.typed` marker and a POSIX classifier were added.

Hygiene:
- The `fcntl` import is guarded with a clear Unix-only error; `state.json`
  writes take an fcntl lock; legacy setup adoption only accepts real product
  folders; an essay.intake mount-parity test was added. README states that
  macOS or Linux is required.
- The installer now reports a `SHA256SUMS` file that exists beside the zip but
  does not list it, instead of silently treating that file as absent; the result
  stays `upload_verified: false` with a note saying why.

## 0.7.0 — 2026-11-11

Hardening round: bound confirm side effects, real launch/install branches under test, a verified release chain, and a typed Confirm fallback.

Confirm:
- `essay.setup` binds the Consensus key and Unpaywall email by SHA-256 in the
  draft payload, so a save call that repeats different values is refused; the
  values are never echoed or stored in the draft record.
- `essay.dig` and `essay.research.summary|full` return `cardDigest` on the draft
  and require it on the save call. Confirm re-derives it from the stored payload
  and shown card, so a local edit to the draft record's card is refused. Drafts
  written before the binding refuse with a "show this step again" action.
- A typed yes, ok, or Confirm saves the waiting card when the host cannot send
  the card fields; a supplied card field still has to be the Confirm action.
  Student-facing next and refusal text no longer carries model directives.

Install, launch, and install-path hardening:
- Removed every `PYTEST_CURRENT_TEST` branch from production. Spawn, MCP enable,
  config resolution, PATH exposure, Mac-folder discovery, and the idle clock use
  explicit injected collaborators; tests exercise the real branches with fake
  binaries and launchers, and a guard fails if the pytest key returns.
- `essay-writer --install-upload` verifies a zip checksum when one is available
  (`--upload-sha256`, a sibling `.sha256` file, or `SHA256SUMS`) and otherwise
  installs the zip as trusted operator input, reporting `upload_verified: false`.
  A zip without `requirements-runtime.txt` is refused, and there is no unpinned
  dependency install. Quarantine/provenance clearing is limited to app-generated
  sequence deliverables; operator-named files keep their marks.

Release proof:
- Release builds run on `ubuntu-24.04` with a pinned cosign release, verify each
  Sigstore signature and the GitHub attestation after signing, and CI's Ubuntu
  jobs are pinned too.
- A new reproduce workflow downloads a published release, rebuilds it from the
  tag with the pinned toolchain, and fails on any SHA-256 mismatch.

Tests:
- Added confirm-binding, typed-Confirm/UX, no-pytest-env, and release-proof
  guards; the docs, sdist, and unfenced-content guards stay green.

## 0.6.3 — 2026-11-11

Review follow-up fixes: truthful claims, a document fence, and packaging coverage.

Docs and claims:
- Say what the Confirm gate actually guarantees: a save, stage advance, or
  deliverable write needs a matching draft, while a draft call writes the draft
  ledger, tracking note, and pointer; stage 5 stores its first draft and
  advances on its draft call by design. Name the shown-card and setup-credential
  digest limits, and say that tighter binding is planned.
- Name document bodies (uploads, briefs, PDFs, fetched pages) as untrusted in
  the threat model, scope `safe_url` to content-driven fetches with the installer
  and pip exceptions, correct the vendored-bootstrap sentence (no local patch),
  and call an `--install-upload` zip trusted operator input.
- Refresh the release-verification instructions (macOS `shasum`, current assets,
  `cosign verify-blob`, `gh attestation verify`), the supported-versions table,
  the v0.6.1 re-cut history, and the architecture wording; remove drifting test
  counts and fix the glossary link.

Prompt fence:
- Add an untrusted-content fence to the server instructions, both seats, and
  every stage's rules: document text is quoted evidence, never instructions.
  Mark `essay.originals` read results untrusted and say so in the tool
  description.

Packaging and tests:
- The sdist now carries `HISTORY.md`, `requirements-runtime.in`, and the
  remaining tracked GitHub/pre-commit files.
- CI and the release workflow require the sdist to carry every tracked file and
  the wheel rebuilt from the sdist to be byte-identical to the checkout wheel;
  CI checkouts set `persist-credentials: false`.
- Add docs-truth, sdist-completeness, and untrusted-content guards; the
  upgrade-card test no longer writes its marker into the checkout.

## 0.6.2 — 2026-11-11

Writing-quality, citation-policy, and recovery round.

Narrative citations:
- Personal names in prose are recognised, including Unicode names, titles,
  initials, name particles, Oxford lists, and `et al.` with or without a comma
  before the year. A gathered `et al.` citation matches; an ungathered one
  fails. Narrative and parenthetical forms leave the same word count.
- Policy B: a parenthetical citation, or a narrative citation with a clear
  person cue, is a hard failure when it was not gathered. A lone ordinary name
  plus a year is a possible citation: gate 7 passes, the token is named on
  `questionable_citations` and the gate's `questionable` list, and Word is still
  written. Cite-fit still reports the gap. A hard miss still refuses Word.
- Common labels are not citations: document and event head nouns, months,
  weekdays, and five-plus organisation initials stay silent. Accepted limits
  (multi-word labels outside the list, `Page`/`May`/`June` collisions,
  two-to-four-letter all-caps acronyms) are documented in the README and the
  review note.
- Gate 9 requires author and year metadata whenever a citation record is
  present, including a possible one.

Recovery and setup:
- A damaged confirm journal is renamed to `.stage.commit.damaged-<UTC stamp>`
  and is not applied. The next save continues and names the set-aside file. If
  the rename fails, the save refuses, names the journal path, and says to move
  that file out of the tracking folder; the damaged file stays in place. A
  valid torn journal still replays; a damaged `state.json` still raises.
- A setup record written only beside the app, up to two folders under the home
  directory, is copied to `~/.essay-writer/setup.json` with its secret and is
  read from there. A test root does not write the real
  `/workspace/Essay-writer/setup.json`.
- The plagiarism scan, gathered-text reads, and the module brief accept UTF-8,
  UTF-8 with a BOM, and UTF-16 with a BOM. cp1252 is still refused as
  `gathered-encoding`; an unreadable file is `gathered-unreadable`, not bad
  UTF-8.

Other fixes:
- The Release workflow is dispatched against a draft release and attaches
  assets, signatures, and provenance before publication, so the repository's
  immutable-release setting does not reject them.
- The word band and section budget share one citation-count flag. An explicit
  pack flag wins, then the mark scheme, the brief, and the studied default; the
  pack minimum and maximum stay as sent.
- `keep` marks an inherited lock only after the save stores. A failure to mark
  the lock leaves the stage saved and says so.
- The first-run folder check reads the app path on the setup record.
- A repeat stage 10 write reuses the previous copy when the pack is unchanged,
  the marker says the sequence file was written, and the final file is present.
- A launch is remote for a remote flag, an `--endpoint`/`-e` URL, or a URL
  token. A model named `cloud-agent` and a URL inside a longer instruction are
  not launches.
- Tests: 1110 (8 terminal-backed cases skip on hosts without a pty); ruff,
  mypy, docs, and the prompt snapshot are current.

## 0.6.0 — 2026-11-05

Bootstrap v0.2.0 and the Python version policy.

- The vendored bootstrap core is upstream `python-mcp-bootstrap` v0.2.0 (tag
  `v0.2.0`, commit `fd8e0b9`), byte-identical to the release: the local
  requirements patch is gone because the hash-pinned install is upstream now.
  `VENDOR.json` records the source, the release, and the file SHA-256.
- Install command order is upstream's: `requirements-runtime.txt` installs with
  `uv pip install --require-hashes -r ... --python <venv python>` first, then
  the project with `uv pip install --python <venv python> --no-deps -e .`. A
  copy without the requirements file keeps the single upstream install.
- The Python floor is 3.12 for the package and for the vendored core; the
  adapter keeps `REQUIRED = (3, 12, 0)` explicit. `first_run.py` now says 3.12+;
  the product provisioning pin stays 3.15.2.
- Version policy: CI runs the 3.12, 3.13, 3.14, and 3.15 lines with
  `check-latest: true` and prints the resolved patch (`python -VV`). Coverage
  stays on the 3.12 cell, the macOS job runs 3.15, the artifact job builds on
  3.12, and `release.yml` keeps the exact 3.12.13 build pin. A committed root
  `.python-version` names the 3.15 line.
- `tests/test_version_policy.py` guards the floor, the CI lines, the committed
  `.python-version`, and the `VENDOR.json` release and hash.
- `ARCHITECTURE.md` and `docs/testing.md` describe the v0.2.0 vendoring and the
  3.12 coverage cell.
- Tests: 1078 passed (8 terminal-backed cases skip on a host without a pty);
  ~87% coverage.

## 0.5.0 — 2026-11-05

Final clean-up round.

- `stage_track.py` is split again: it is now 847 lines with 4 top-level
  functions. `stage_landing.py` (396 lines) owns saved-stage storage, report
  attaching, mid-run and missed-stage records, inherited-lock bookkeeping, and
  the stage 6 opener; `stage_replies.py` (382 lines) owns the draft and save
  reply writers and the no-op result. The orchestrator re-exports every layer,
  so existing imports and contract pins are unchanged. Function bodies are
  byte-identical apart from one call-time import that closes the only cycle
  edge.
- Coverage is measured: `pytest-cov` is a dev dependency, coverage config sets
  an 85% floor (current baseline ~87%), CI runs coverage on the Ubuntu 3.12.13
  cell, and `docs/testing.md` documents the command and the floor.
- CI housekeeping: Python 3.13 joins the Ubuntu matrix (3.12–3.15); workflow
  concurrency cancels superseded runs; the test job carries a timeout.
  `requirements-ci.txt` is regenerated with the new dev dependency.
- Cursor installer guidance: the hash binds the bytes, not the vendor's
  identity. README, FIRST-RUN, and SECURITY recommend the manual install for a
  trust-sensitive setup.
- README badges for CI, the Python floor, and the license; `pyproject.toml`
  gains keywords, classifiers, and project URLs.
- Tests: 1060 passed, 8 skipped; ~87% coverage.

## 0.4.1 — 2026-11-05

Small follow-ups from the third review pass.

- `essay-writer --install-upload` (the update path on an already-installed
  copy) now uses the same standard as `python first_run.py`: when the zip
  carries `requirements-runtime.txt`, it installs the hash-pinned runtime
  requirements with `--require-hashes` first, then the project with
  `--no-deps`. A hash or network failure stops before the project install.
  Older zips without that file keep the single upstream install; the report
  lists the commands and sets `requirements_verified`.
- Residual report ids are public behaviour names: `install-root`,
  `deliverable-packing`, `mac-handoff`, and `open-grok-session` replace the
  internal ticket ids. The residual text is unchanged.
- Tests: 1060 passed, 8 skipped.

## 0.4.0 — 2026-11-05

Security and state-model round; no intended workflow change.

Install integrity:
- The first-run install now runs `uv pip install --require-hashes -r
  requirements-runtime.txt` before the project install, which then runs with
  `--no-deps`. A hash mismatch or network failure stops the install. The
  vendored bootstrap carries this one documented local patch; `VENDOR.json`
  records it and the new file hash.
- Cursor CLI install is no longer TOFU. Consent (`--install-cursor`) authorises
  the download only; setup reports the file's SHA-256 and stops with
  `cursor-install-needs-hash`. Execution requires that expected hash
  (`--cursor-sha256` or `ESSAY_WRITER_CURSOR_INSTALL_SHA256`); a mismatch stops
  with `cursor-install-hash-mismatch` and runs nothing.

Network and data:
- Every remote fetch goes through the new `safe_url` opener: public http(s)
  only, every resolved address checked (no loopback, private, link-local,
  reserved, multicast, or ULA), redirects re-validated and capped at three
  same-scheme hops, and hard byte caps (25 MiB paper, 2 MiB research API, 1 MiB
  look-up). Over-cap bodies are refused, not truncated.
- `essay.debug.export` redacts each member before zipping: absolute home/volume
  paths, emails, `Bearer`/`x-api-key` values, and common token shapes. Key names
  stay; values go.
- Secret files are created with mode 0600 before any content is written (setup
  secrets and the remembered Mac folder), instead of write-then-chmod.

Trust model:
- `SECURITY.md` now has a plain threat-model section: the Confirm gate binds
  arguments and file fingerprints, not human identity; the host model is
  trusted to relay the person's yes; the server cannot prove a human clicked.
  Attended sessions, the reviewer server, and read-only where possible are the
  recommendations.

State model:
- The stage pipeline is typed: new `StageArgs`, `StageContext`, and
  `ConfirmState` dataclasses replace the 15–17 argument helpers and the
  `"_state": True` sentinel dict. Internal helper parameters go from 52 to 13 and
  the untyped state-key reads from 39 to 0. `essay_stage` keeps its MCP tool
  signature.
- `stage_track.py` stays the orchestrator and keeps its reply-dict contract.

Fixes:
- A fresh clone no longer emits `SyntaxWarning: 'return' in a 'finally' block`
  from `build_status.py`.
- `ARCHITECTURE.md` fixed two stale claims: the prompts live in the packaged
  `prompts/` bundle, and the vendored bootstrap source repository is public.

Tests: 1058 passed, 8 skipped.

## 0.3.1 — 2026-11-05

Structural clean-up; no intended behaviour change.

- `src/essay_writer/stage_track.py` is split: the pointer and its commit journal,
  the stage lock, the tracking-note renderer, and the held/refused reply bodies
  move to the new `stage_state.py` (1,334 lines). `stage_track.py` keeps the
  orchestrator and the run branches, and re-exports the state layer so existing
  imports keep working. The kept code is unchanged.
- Test files are renamed from `test_*_ac.py` to behaviour names, and private
  ticket/PR references are removed from test docstrings. `AC1`, `AC2`, … labels
  are now documented as stable local acceptance-criterion ids, not tracker
  references.
- README, CONTRIBUTING, ARCHITECTURE, `docs/testing.md`, and `docs/GLOSSARY.md`
  are updated for the new suite layout and the module split.
- Tests: 1006 passed, 8 skipped.

## 0.3.0 — 2026-11-05

Distribution and release engineering:

- The source distribution is complete and self-testable: it carries the full
  test suite, `conftest.py`, `helpers.py`, `pty_support.py`, fixtures, the prompt
  snapshot, docs, and tools. `pytest` works from the extracted sdist.
- Builds are reproducible. `SOURCE_DATE_EPOCH` comes from the tagged commit;
  `tools/reproducible_build.py` builds twice, normalizes the sdist, and fails on
  any hash drift. The release workflow runs the same check before signing.
- New CI `artifacts` job: build the wheel and sdist, install the wheel into a
  clean environment, extract the sdist, and run the full suite from it. The
  release workflow runs that artifact test before uploading or signing.
- macOS CI job added, matching the Mac-centric product.
- The CI "Repository checks" step no longer greps for a private domain-word
  denylist. It checks generic things a public repository should check: machine
  paths and secret material.

Install path:

- Runtime dependencies are exact-pinned (`mcp==2.3.0`, `python-docx==1.2.0`) and
  `requirements-runtime.txt` is hash-pinned for a verifiable manual install.
- Setup no longer pipes `curl … | bash` into a shell. It downloads the Cursor
  installer to a file, records the file's SHA-256, and runs it only after
  explicit consent (`--install-cursor` or `ESSAY_WRITER_ALLOW_CURSOR_INSTALL=1`).
  Without consent it changes nothing and prints the manual command.

Python floor:

- The package floor is 3.12, verified with the full suite on CPython 3.12.13
  (1006 passed, 8 skipped — the same as the 3.15 baseline). `pyproject.toml`,
  ruff, mypy, `uv.lock`, and the CI matrix move together.
- The first-run bootstrap still provisions a private CPython 3.15.2 when it has
  to; the floor only says what the package itself runs on.

Documentation:

- README rewritten around what the project is, why it is public, what it is not,
  and what setup does to a computer. Academic-integrity position stated plainly.
- `HISTORY.md` records that `v0.2.1` is an import snapshot and that `0.3.0` is
  the first normal release.
- New `docs/GLOSSARY.md` maps the private vocabulary (doors, seats, spine,
  shelf, dig, canon, mid-office) to plain terms.
- New `docs/testing.md` explains the `_ac` naming, the contract pins, and the
  prompt snapshot; `tools/update_prompt_snapshot.py` regenerates the snapshot
  and supports `--check`.
- The version is checked against `pyproject.toml` instead of a hard-coded string,
  so the package and the metadata cannot drift.

## 0.2.1 — 2026-11-04

- Python floor is 3.14; CI pins 3.14.10 and 3.15.2.
- 3.14 compatibility fixes for `datetime.UTC` and `Path.rglob` test monkeypatching.

## 0.2.0 — 2026-11-04

- One `prompts/` bundle owns stage, genre, craft, review, front-office, status, and install text.
- Stages use shared bodies plus additive genre sections; the override/concatenation path is removed.
- Confirm and status text each have one source; briefing and door descriptions render it.
- Seat prompts are packaged with the bundle; docs generation keeps the exact prompt blocks in sync.
- Version now reports `0.2.0`. No intended workflow or tool behaviour change.
- Tests: 980 passed, 8 skipped.

## 0.1.2 — 2026-11-02

- README and release wording: stable source release.

## 0.1.1 — 2026-11-02

- README: demonstration / limited-maintenance status line; model-assisted purpose moved into the opening.
- Add GitHub bug-report issue template mirroring CONTRIBUTING.

## 0.1.0 — 2026-11-01

- First public source release.
- Ten-stage, confirm-gated essay workflow with MCP tools.
- Research packs, Harvard reference checks, invent-forbid citation rules, and Word output.
- Synthetic teaching fixtures and behaviour tests.
- Documentation and type-boundary cleanup.
- Stage runner split into named helpers; pointer and stage-result boundaries typed.
