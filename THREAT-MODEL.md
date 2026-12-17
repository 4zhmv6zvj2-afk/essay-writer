# Threat model: Essay Writer
<!-- threat-model-format: 1 -->

## System
Essay Writer is a local stdio MCP server (`essay-writer` for the writer seat, `essay-writer --reviewer` for the independent reviewer seat) and companion CLI (bootstrap, upload installer, self-updater, macOS key dialog, Antigravity App plugin attach) targeting Python 3.12+ on macOS and Linux (POSIX `fcntl`).
It runs single-tenant and locally under the user's OS account, driven by a host LLM client (Grok Bot / Grok Build in `/workspace` or Antigravity App on macOS under `~/Library/Application Support/EssayWriter`); there is no network listener, central server, or bundled API key.
Students or local operators (primarily non-coding users who do not use terminals and prioritize zero-friction UX) run it in attended sessions from source archives or GitHub releases.
Runtime ships `src/essay_writer/**`, `first_run.py`, `placeholders/mcp.config.json`, and `requirements-runtime.txt`; `tests/**`, `tools/**`, `docs/**`, `.github/**`, and `.cursor/**` ship in the sdist for tests/docs/CI rather than in the wheel.

## Principals
- P1 Remote scholarly APIs, paper hosts, and GitHub release endpoints: external HTTP(S) servers contacted for search, DOI resolution, PDF downloads, and `--update`. Controls: DNS responses, HTTP status/headers, redirect `Location` targets, JSON/Atom XML/HTML/PDF/tarball payloads. Trusted for: nothing (release assets trusted only after SHA-256 and optional Sigstore verification).
- P2 Untrusted document and handoff-archive authors: authors of briefs, uploaded PDFs, `.docx` files, photos, or `.zip` handoff bundles. Controls: file contents, filenames, embedded prompt-injection text, zip headers/entries/sizes, `.docx` XML. Trusted for: nothing.
- P3 Host LLM client (Essay Bot / Grok Build / Antigravity App): local MCP client relaying user intent over stdio; may be steered by `P1`/`P2` text in context. Controls: MCP tool names and JSON arguments (`action`, `essay_id`, `tx_id`, locators, URLs, draft markdown, setup paths/keys). Trusted for: relaying human checkpoint confirmations truthfully, keeping operator notes out of student chat, and running attended (`SECURITY.md`); not trusted to bypass `sequence.db` pending transactions, reviewer seat separation, path confinement, or SSRF filters.
- P4 Local co-resident OS account on a shared host: another unprivileged local user on the same machine (open-source users may run on shared computers). Controls: reads of world-readable (`0644`) files and shared temp directories. Trusted for: nothing.
- P5 Local operator / student: human user running CLI commands and approving Confirm cards in attended sessions. Controls: CLI flags, env vars (`ESSAY_WRITER_ROOT`, `ESSAY_WRITER_TRUSTED_EGRESS`, API keys), local filesystem, and upload zip selection. Trusted for: machine administration, choosing trusted upload archives, and reviewing Confirm cards.

## Assets
- A1 User secrets and local machine metadata: `setup.secrets.json` (`CONSENSUS_API_KEY`, `OPENALEX_API_KEY`, `ESSAY_WRITER_UNPAYWALL_EMAIL`, `ESSAY_WRITER_TRUSTED_EGRESS`), environment tokens, and local user/volume paths.
- A2 Host OS and code-checkout integrity: command execution under the user account, files outside the essay workspace, and tracked code under `src/`, `tests/`, `docs/`.
- A3 Private/internal network and cloud metadata endpoints: loopback, RFC1918, link-local, IMDS (`169.254.169.254`), IPv6 ULA, and non-HTTP schemes reachable from the host or cloud workspace.
- A4 Workflow, checkpoint-approval, and independent-review integrity: `sequence.db` pending transactions (`pending_tx`), `base_ir_sha256` / `plan_sha256` bindings, Stop 1/3/4 student approvals, monotonic manuscript revisions, sequence isolation, and writer-vs-reviewer seat separation.
- A5 Release and installation supply-chain integrity: hash-pinned runtime dependencies, reproducible builds, Sigstore signatures, and consent/hash-gated Grok Build installation.

## Wanted
- W1 SSRF, DNS rebinding, redirect smuggling, cross-host auth header leakage, or oversized-body OOM on outbound fetches. Where: S3, S5. Why: URLs come from remote metadata or model arguments and execute inside the user's host or cloud workspace.
- W2 Path traversal, symlink escape, zip-slip, cross-essay access, or writes landing inside the code checkout or outside the active workspace. Where: S1, S2, S4, S5. Why: untrusted archive entries, filenames, and model-supplied locators must stay confined to the essay tree.
- W3 Secret disclosure or overly broad permissions: leaking API keys, emails, tokens, or real home/volume paths into tool replies, `debug.log`, `incident.jsonl`, `debug.zip`, or writing secret files wider than `0600`. Where: S1, S6, S7. Why: secrets and local machine paths must stay out of chat transcripts, shared exports, and other local accounts.
- W4 Confirm-gate, fingerprint, or reviewer-seat bypass allowing saves, deliverable writes, or `PASS` verdicts without a matching on-disk preview ledger or from the writer seat. Where: S1. Why: two-step Confirm and separate-seat review are the core controls against steered host models.
- W5 Unverified or unpinned code execution during bootstrap, upload install, self-update, macOS dialog launch, or Grok Build child spawn (shell injection, unpinned `pip`, missing SHA-256 check, or remote/cloud agent flags). Where: S5, S6. Why: install, update, and child-process paths run with the operator's OS privileges.
- W6 CI or release-pipeline tampering enabling unpinned actions, non-reproducible artifacts, or unsigned releases. Where: S8. Why: GitHub releases are the sole distribution channel and users rely on hash and Sigstore verification.

## Not wanted
- N1 Host model (`P3`) submitting a valid two-step preview-then-Confirm sequence without human approval in an unattended session.
  Reason: accepted risk (MCP stdio cannot prove a human clicked Confirm; sessions are intended to run attended). Source: `SECURITY.md#threat-model`.
- N2 Staged previews writing `pending_tx` rows in `sequence.db` before confirmation, or `commit_section` saving a drafted section immediately (recorded honestly as awaiting student review and independent review before compile).
  Reason: accepted risk / by design. Source: `SECURITY.md#threat-model`, `README.md`.
- N3 Co-resident local accounts (`P4`) reading non-secret workspace files or `sequence.db` (published with mode `0644`).
  Reason: accepted risk (only `setup.secrets.json` and `incident.jsonl` use `0600`). Source: `SECURITY.md#known-limits`.
- N4 Unsandboxed filesystem and network access by the local `grok` CLI host during attended sessions.
  Reason: accepted risk (the host intentionally runs under the user's account). Source: `SECURITY.md#known-limits`.
- N5 Malicious build-backend execution inside an operator-supplied `--install-upload` zip when no checksum is present (`upload_verified: false`).
  Reason: trusted principal (`P5` must supply trusted archives). Source: `SECURITY.md#scope`.
- N6 Outbound traffic routed through an operator-configured `ESSAY_WRITER_TRUSTED_EGRESS` fake-IP proxy inside `198.18.0.0/15`.
  Reason: trusted principal / explicit operator opt-in. Source: `SECURITY.md#scope`.
- N7 Academic integrity policy enforcement and Windows platform support.
  Reason: out of scope / unsupported platform (POSIX `fcntl` required). Source: `README.md`.
- N8 Opt-in (non-default) Sigstore signature verification (`--verify-signature`) during `essay-writer --update`.
  Reason: accepted risk (target users are non-coding users who do not use terminals and prioritize UX over requiring a `cosign` install; default updates rely on HTTPS to allowlisted GitHub hosts plus `SHA256SUMS`). Source: owner decision, `SECURITY.md#scope`, `README.md`.
- N9 Mounting `essay-reviewer` alongside `essay-writer` in one Antigravity plugin `mcp_config.json` (and Grok Build `.grok/config.toml`) by default.
  Reason: accepted risk (target users are non-coding users who prioritize single-plugin, zero-friction UX over manually configuring separate host profiles; independent review relies on prompt/workflow separation plus deterministic server-side Word, citation, gate, and Confirm checks in attended sessions, and `--no-reviewer` remains available for stricter separation). Source: owner decision, `README.md`, `docs/antigravity-setup.md`.

## Validation
- V1 A finding must name the principal (`P1`–`P5`), entry point (MCP tool, CLI flag, or workflow trigger), controlled input, violated invariant or missing check (file and symbol), and concrete impact on an asset (`A1`–`A5`).
- V2 Findings on SSRF, path confinement, or archive extraction must provide a concrete input (URL/redirect, locator, or archive member) that passes the named validator in `safe_url.py`, `paths.py`, `known_paths.py`, or `sequence_handoff.py`.
- V3 Security regression suite (offline): `.venv/bin/python -m pytest -q tests/test_security_regression.py tests/test_safe_url.py tests/test_sequence_handoff.py tests/test_untrusted_content.py tests/test_install_hardening.py tests/test_update.py`.
- V4 Full local fast gate: `.venv/bin/python tools/run_gates.py --allow-dirty`.

## Surfaces
### S1 MCP Writer & Reviewer Tools (Checkpoints, State & Seat Isolation)
- paths: `src/essay_writer/server.py`, `src/essay_writer/mcp/server_vnext.py`, `src/essay_writer/mcp/confirm_mw.py`, `src/essay_writer/store/sequence_db.py`, `src/essay_writer/engine/fsm.py`, `src/essay_writer/engine/gates.py`, `src/essay_writer/engine/reviewer.py`, `src/essay_writer/engine/compiler.py`, `src/essay_writer/workspace/vnext_projects.py`, `src/essay_writer/workspace/confirm.py`, `src/essay_writer/install/setup.py`, `src/essay_writer/word/render.py`, `src/essay_writer/word/writing_sheet.py`, `src/essay_writer/diagnostics/pack_backup.py`, `src/essay_writer/workspace/state.py`, `src/essay_writer/workspace/durable.py`, `src/essay_writer/workspace/known_paths.py`, `src/essay_writer/prompts/**`
- reached by: P3, P2
- input: MCP JSON tool arguments (`action`, `essay_id`, `tx_id`, `stage_preview`, draft markdown, setup paths/keys, review verdicts).
- invariants:
  - I1 Staged previews and Stops 1/3/4 approvals bind to `base_ir_sha256` and `plan_sha256` in `sequence.db` (`pending_tx`), resolve via MCP Form Elicitation or explicit `confirm_action`, and refuse stale previews if the plan or draft changed. Enforced: `src/essay_writer/mcp/confirm_mw.py` `stage_pending_action`, `resolve_pending_action`, `src/essay_writer/mcp/server_vnext.py` `_execute_confirmed_payload`.
  - I2 `essay_review` is mounted only on `--reviewer` (`build_vnext_reviewer_server`), inspects `sequence.db` strictly read-only (`?mode=ro` + `PRAGMA query_only = ON`), and refuses any non-`reviewer` seat. Enforced: `src/essay_writer/mcp/server_vnext.py` `build_vnext_reviewer_server`, `dispatch_writer_tool`, `dispatch_reviewer_tool`, `src/essay_writer/engine/reviewer.py` `inspect_for_review`, `record_review_verdict`.
  - I3 Sequence state commits serialize behind a POSIX `fcntl` lock inside single-file `sequence.db` (`PRAGMA journal_mode = DELETE`, `synchronous = FULL`), enforce monotonic manuscript revisions, and keep pre-update legacy folders strictly read-only (`legacy-format-readonly`). Enforced: `src/essay_writer/store/sequence_db.py` `SequenceStore._write_tx`, `save_manuscript`, `is_legacy_readonly_folder`.
  - I4 Durable writes (unless `host_config=True`) refuse destinations inside the code checkout (`src/`, `tests/`, `docs/`, dotfiles). Enforced: `src/essay_writer/workspace/durable.py` `replace_bytes`, `src/essay_writer/workspace/known_paths.py` `repo_save_refused`, `refuse_repo_write`.
  - I5 `essay_setup` binds secret inputs by SHA-256 hash in the preview payload, omits them from replies, and writes `setup.secrets.json` directly with mode `0600`. Enforced: `src/essay_writer/install/setup.py` `essay_setup`, `write_secret_text`.
  - I6 Server instructions (`vnext/instructions.md`) and original-file reads fence external text as untrusted evidence (`UNTRUSTED_FENCE`, `"untrusted": True`). Enforced: `src/essay_writer/mcp/server_vnext.py` `vnext_instructions`, `src/essay_writer/workspace/files.py` `essay_originals`.
- sinks: `sequence.db` writes, `.docx` and provenance compilation, `setup.json` / `setup.secrets.json` writes, and sealed review verdict storage.

### S2 Workspace Path Resolution, Intake & File Reads
- paths: `src/essay_writer/workspace/paths.py`, `src/essay_writer/workspace/files.py`, `src/essay_writer/workspace/vnext_projects.py`, `src/essay_writer/brief/vision.py`, `src/essay_writer/brief/brief_*.py`, `src/essay_writer/citations/not_in_sources.py`, `src/essay_writer/install/quarantine.py`, `src/essay_writer/workspace/user_place.py`
- reached by: P2, P3
- input: filenames, relative locators, module/sequence IDs, uploaded briefs, PDFs, `.docx` drafts, photos.
- invariants:
  - I7 Relative reads and locators reject absolute paths, `..`, NUL bytes, dotfiles, cross-essay locators, and resolved escapes outside the base folder. Enforced: `src/essay_writer/workspace/paths.py` `confine`, `locator_target`, `ESSAY_ID`, `SEQUENCE_ID`.
  - I8 Research path checks refuse roaming roots (home, whole `Documents`, `/Volumes`, `/`) and checkout saves. Enforced: `src/essay_writer/workspace/known_paths.py` `allow_research_path`, `is_roam_root`.
  - I9 Legacy beside-app setup adoption accepts only records naming a real product folder beside the record. Enforced: `src/essay_writer/workspace/paths.py` `_legacy_record`, `_legacy_app_is_product`.
- sinks: local file reads, `python-docx` parsing, copies/moves into `uploads/` and `Essay-writer/`, macOS `removexattr` (`clear_mac_quarantine`).

### S3 Outbound Network Fetches (Search, Resolvers, Paper Downloads & Opt-In Decision Audits)
- paths: `src/essay_writer/research/safe_url.py`, `src/essay_writer/research/search.py`, `src/essay_writer/research/downloads.py`, `src/essay_writer/research/download_state.py`, `src/essay_writer/research/resolvers.py`, `src/essay_writer/research/research.py`, `src/essay_writer/research/decision_client.py`, `src/essay_writer/research/decision_audit.py`, `src/essay_writer/citations/cite_open.py`
- reached by: P1, P3
- input: URLs from model arguments or scholarly APIs, DNS responses, redirect `Location` headers, HTTP bodies, and (only when separately opted in via `ESSAY_WRITER_DECISION_AUDIT`) scrubbed planned claims, cited draft sentences, and bounded verified PDF page excerpts.
- invariants:
  - I10 Outbound URL opens allow only `http`/`https`, default ports, no userinfo, no control chars, and require every resolved IP to be public (or inside opted-in `198.18.0.0/15` subnets via `ESSAY_WRITER_TRUSTED_EGRESS`). Enforced: `src/essay_writer/research/safe_url.py` `_checked_url`, `_public_address`, `_trusted_networks`.
  - I11 Sockets connect directly to validated IPs (blocking DNS rebinding) with original-hostname SNI and TLS 1.2+, re-validate up to 3 same-scheme redirects, and strip auth/cookie headers cross-host. Enforced: `src/essay_writer/research/safe_url.py` `_open_pinned_socket`, `_GuardedRedirectHandler.redirect_request`, `_configure_tls_context`.
  - I12 Response bodies enforce hard per-caller byte caps (25 MiB papers, 2 MiB search APIs, 1 MiB lookups), and saved PDFs require `%PDF-` magic and non-HTML content. Enforced: `src/essay_writer/research/safe_url.py` `_read_capped`, `src/essay_writer/research/downloads.py` `classify_download`.
  - I12a Opt-in student-prose and verified PDF-excerpt egress for semantic plan/claim auditing requires `ESSAY_WRITER_DECISION_AUDIT` (strictly independent of `ESSAY_WRITER_DECISION_RERANK`, fail-closed on `local`/invalid providers and offline resolver modes), normalizes HTML entities to a bounded fixed point before redacting emails/paths (including `file://` and `label:`-prefixed POSIX/tilde/Windows paths)/tokens/BiDi/control chars while preserving legitimate bracketed academic notation (`[P1]`/`[S1]`/`[C14]`/`[R1]`/`[src01]`/`[secondary via src01]`) inside JSON-escaped fields, sends only allowlisted JSON envelopes with opaque IDs (never `student_note`, cover fields, locators, filenames, or ADC files; Stop 1 never sends author surnames, whereas Phase 4 Text and Visual Lanes include up to `6` scrubbed source author surnames or intact corporate names per cited source `<= 80` chars each solely to avoid false-positive `secondary_citation_risk` advisory flags while still stripping primary authors/years/pages from inline citations) within `safe_url.MAX_POST_BODY_BYTES` (`128 KiB`, and capped at `24,000` estimated tokens for OpenRouter; Phase 4 Text Lane groups up to `60` cited sentences into source-affinity micro-batches of `<= 5` claims with a `>= 400`-char passage floor and `25.0s` wall-clock ceiling, attaching qualitative-only `cXX_secondary` and Text-only `cXX_patchwrite` piggybacks plus a tri-state batch `prompt_injection_detected` sentinel matching Place 1 discovery/snowball rerank sentinel), pins hosts with `allow_redirects=False`, and caches only validated qualitative labels, advisory flags (`secondary_citation_risk`, `close_paraphrase_verify`), tri-state single-source sentinel booleans (`flagged: true` dominates `false`), and string failure keys (zero floats) in a hidden `0600` symlink-guarded `schema_version: 2` `.decision-audit-cache.json` (`<= 256 KiB`, per-namespace LRU caps `plan: 64`, `claim: 512`, `claim_multimodal: 128`, sibling `sentinel: 256` evicting `flagged=false` before `flagged=true`, excluded from exports/backups). When `ESSAY_WRITER_DECISION_AUDIT=1` and a Gemini provider (`google_cloud` or `gemini`) is active, Phase 4 Two-Lane Claim Grounding resolves the Visual Lane first (strictly disjoint from the Text Lane): up to 3 cited hash-verified PDF pages per review triggered by low body text (`< 150` chars), large raster images (`> 25%` page area), or figure/table/chart/graph/panel/map cues on pages with visual objects may be extracted strictly in memory as metadata-stripped, annotation-free single-page PDF slices (`application/pdf`, `resolution: "high"`, rejecting pages with interactive annotations/forms to prevent hidden review comments from leaking) with a color-safe `>= 110` DPI RGB Sub-filtered PNG fallback (`<= 1.2 MiB` per page, `<= 4 MiB` total raw bytes, `<= 6 MiB` host-pinned multimodal POST cap restricted to `aiplatform.googleapis.com` / `generativelanguage.googleapis.com` with `allow_redirects=False`, zero disk image/slice writes, never sent to OpenRouter); visual attachments bypass text-based redaction, and Google Cloud Decisions API (Preview) retains derived tokens for multimodal inputs in memory for up to 24 hours (`disableCache` does not disable multimodal Preview caching, whereas text-only calls are unaffected). Enforced: `src/essay_writer/research/safe_url.py` `open_url`, `src/essay_writer/research/decision_client.py` `decision_audit_opted_in`, `has_gemini_audit_provider`, `evaluate_decisions_with_meta`, `evaluate_multimodal_decisions_with_meta`, `src/essay_writer/citations/cite_open.py` `extract_printed_page_visual_metrics`, `slice_pdf_page_bytes`, `render_pdf_page_png_bytes`, `extract_pdf_page_visual_attachment`, `src/essay_writer/research/decision_audit.py` `scrub_audit_text`, `audit_plan_evidence`, `audit_draft_grounding`.
- sinks: outbound TCP/TLS connections, writing downloaded PDFs to `uploads/<module>/`, sending API credentials to external search/decision endpoints, and writing qualitative-only `.decision-audit-cache.json` (`0600`).

### S4 Portable Sequence Handoff (`essay_project` export/import)
- paths: `src/essay_writer/workspace/sequence_handoff.py`
- reached by: P2, P3, P5
- input: `.zip` archive path, zip entries/headers, `manifest.json` metadata and payload bytes.
- invariants:
  - I13 Import rejects symlinks on the zip path (`lstat`) and inside zip entries, duplicate entries, traversal, dotfiles, setup files (`setup.json`, `setup.secrets.json`), and paths outside `sequence/`, `module/`, `uploads/`, `kb1/` or reserved module names. Enforced: `src/essay_writer/workspace/sequence_handoff.py` `_inspect_archive`, `_validate_arcname`, `_is_zip_symlink`.
  - I14 Import enforces a shared 512 MiB decompressed cap, 2,000-file cap, strict integer `format_version == 1`, and 1:1 manifest SHA-256 + byte-length verification, staging atomically without overwriting existing sequences. Enforced: `src/essay_writer/workspace/sequence_handoff.py` `_read_bounded_member`, `_inspect_archive`, `_import_sequence`.
- sinks: zip decompression, staging and writing files into `Essay-writer/`, `uploads/`, and `KB1/`.

### S5 Bootstrap, Upload Installer & Release Self-Updater
- paths: `bootstrap.sh`, `bootstrap.ps1`, `first_run.py`, `src/essay_writer/install/python_bootstrap.py`, `src/essay_writer/_vendor/**`, `src/essay_writer/install/first_run*.py`, `src/essay_writer/install/update.py`, `src/essay_writer/install/host_env.py`
- reached by: P1, P5
- input: CLI flags, Stage 1 env overrides (`MCP_BOOTSTRAP_NO_UV_DOWNLOAD`, `MCP_BOOTSTRAP_STARTER`, `MCP_BOOTSTRAP_UV`), pinned `uv` release archives, `src/essay_writer/_vendor/VENDOR.json`, uploaded release zip + checksums, GitHub Releases JSON/Atom XML, downloaded `.tar.gz`, `SHA256SUMS`, `.sigstore.json`, remote `install.sh`.
- invariants:
  - I15 Bootstrap, `--install-upload`, and `--update` require hash-pinned `requirements-runtime.txt` (`--require-hashes`) before installing the package with `--no-deps`, with no unpinned fallback. Enforced: `src/essay_writer/install/python_bootstrap.py` `_requirements_missing`, `src/essay_writer/install/first_run_install.py` `_install_commands`, `src/essay_writer/install/update.py` `apply_update`.
  - I15a Stage 1 starters (`bootstrap.sh`, `bootstrap.ps1`) gate pinned `uv` `0.13.7` HTTPS archive downloads behind `--install-python` consent, verify SHA-256 against the embedded manifest before tar/zip inspection or extraction, reject path traversal and symlinks/non-regular entries (`bootstrap.sh`) or validate paths and stream-copy only the single `uv.exe` entry (`bootstrap.ps1`), and emit `needs_uv` (exit `4`) when `MCP_BOOTSTRAP_NO_UV_DOWNLOAD` is set or on an unsupported/non-glibc platform. Enforced: `bootstrap.sh` `download_file`, `compute_sha256`, `resolve_uv_archive`, `is_linux_glibc`; `bootstrap.ps1` `Get-WindowsPlatformKey`, `Get-FileHash`, `ZipFile`.
  - I16 `--update` fetches only over HTTPS from allowlisted GitHub hosts via `safe_url`, rejects XML DTD/entities in the Atom feed, verifies `SHA256SUMS` (refusing conflicts) and optional `cosign` OIDC identity, and blocks symlinks/traversal in tar extraction. Enforced: `src/essay_writer/install/update.py` `_checked_asset_url`, `_feed_tag`, `_sum_for`, `_verify_cosign_bundle`, `_safe_extract`.
  - I17 Automated Grok Build install is refused on macOS, requires explicit consent to download `https://x.ai/cli/unified/install.sh`, and executes with fixed argv (`shell=False`) only when `--grok-sha256` matches the downloaded SHA-256. Enforced: `src/essay_writer/install/first_run_install.py` `ensure_grok`, `_run_grok_installer`.
- sinks: Stage 1 HTTPS `uv` archive download (`curl`/`wget`/`Invoke-WebRequest`), project-local `.uv-bin/` extraction, `pip install`, `bash <downloaded-script>`, `tarfile.extractall`, `zipfile` extraction, `cosign` execution.

### S6 Host Integrations & Subprocess Runners
- paths: `src/essay_writer/install/antigravity_plugin.py`, `src/essay_writer/install/mac_keys_dialog.py`, `src/essay_writer/install/first_run_host.py`, `placeholders/mcp.config.json`
- reached by: P3, P5
- input: CLI flags (`--attach-antigravity`, `--plugin-dir`, `--set-keys`), desktop dialog text.
- invariants:
  - I18 `--set-keys` runs only static AppleScript templates via fixed `/usr/bin/osascript -` (`shell=False`, no interpolation), masks API keys, omits raw secrets from responses, and writes `setup.secrets.json` as `0600`. Enforced: `src/essay_writer/install/mac_keys_dialog.py` `_run_osascript`, `set_keys_via_mac_dialog`, `_persist_updates`.
  - I19 Host configuration attach writes only local stdio commands inside the user's host config without shell interpolation or remote proxy overrides. Enforced: `src/essay_writer/install/first_run_host.py`, `src/essay_writer/install/antigravity_plugin.py`.
  - I20 Antigravity plugin attach and MCP entry builders emit only local stdio executable commands and reject remote URL fields (`url`, `uri`, `serverUrl`). Enforced: `src/essay_writer/install/antigravity_plugin.py` `antigravity_launch_entry`, `src/essay_writer/install/first_run_host.py` `mcp_entry`.
- sinks: `subprocess.run` (`osascript`), writing plugin config under `~/.gemini/config/plugins/essay-writer/` and `.grok/config.toml`.

### S7 Diagnostics, Incident Logging & Debug Export
- paths: `src/essay_writer/diagnostics/debug_log.py`, `src/essay_writer/diagnostics/redaction.py`, `src/essay_writer/diagnostics/incident.py`, `src/essay_writer/diagnostics/operator_event.py`, `src/essay_writer/diagnostics/vnext_health.py`
- reached by: P3, P4, P5
- input: tool arguments/results, exception classes/messages, on-disk operator logs packed into `debug.zip` or `support.zip`.
- invariants:
  - I21 `debug.zip` export redacts secret fields, `Bearer`/`x-api-key`/query keys, common token prefixes, emails, and home/volume roots before zipping; `note_call` scrubs secret values before writing `debug.log`. Enforced: `src/essay_writer/diagnostics/debug_log.py` `redact_text`, `scrub`, `essay_debug_export`.
  - I22 Always-on `incident.jsonl` is created directly with mode `0600`, rotates at 200 lines / 256 KiB, and stores only allowlisted codes/messages (no free-form exceptions, essay prose, paths, or secrets). Enforced: `src/essay_writer/diagnostics/incident.py` `note`, `_append_bytes`, `ALLOWED_MESSAGES`.
- sinks: writing `debug.log`, `incident.jsonl`, `debug.zip`, `support.zip`.

### S8 CI, Reproducible Build & Release Pipeline
- paths: `.github/workflows/*.yml`, `tools/reproducible_build.py`, `tools/normalize_sdist.py`, `tools/check_repo_hygiene.py`, `tools/check_release_version.py`, `MANIFEST.in`, `requirements-*.txt`
- reached by: P1, P5
- input: pull-request diffs, git tags, lockfiles, build inputs.
- invariants:
  - I23 Workflows default to `contents: read` with `persist-credentials: false`, pin actions to full commit SHAs, and install build/CI tooling with `--require-hashes`. Enforced: `.github/workflows/ci.yml`, `.github/workflows/release.yml`.
  - I24 Releases verify draft tag alignment with `pyproject.toml`/`CHANGELOG.md`, require two byte-identical reproducible builds under `SOURCE_DATE_EPOCH`, enforce sdist completeness, and verify `cosign` Sigstore signatures before finishing. Enforced: `.github/workflows/release.yml`, `tools/reproducible_build.py`, `tools/check_release_version.py`.
- sinks: publishing signed GitHub release artifacts, CI execution on untrusted PRs.

## Global invariants
- G1 Production subprocess calls pass fixed argv lists with `shell=False` (no shell interpolation). Enforced: `pyproject.toml` `[tool.ruff.lint]` (`S` rules) and callers in `install/mac_keys_dialog.py`, `install/first_run_install.py`, `install/update.py`.
- G2 Secret files (`setup.secrets.json`, `incident.jsonl`) are created directly with `0600` via `os.open` before any bytes are written. Enforced: `src/essay_writer/install/setup.py` `write_secret_text`, `src/essay_writer/diagnostics/incident.py` `_append_bytes`.
- G3 Tracked repository files contain no private key blocks, common token prefixes, local notes, or non-placeholder home/volume paths. Enforced: `tools/check_repo_hygiene.py` `scan_repo`, `.github/workflows/ci.yml`.
