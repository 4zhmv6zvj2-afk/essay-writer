# Tests

The suite is the main safety net for a prompt-driven product: the prompts and
checks *are* the behaviour, so most tests assert observable outcomes (tool
results, files on disk, Word XML) rather than implementation details.

## Which test does what?

| Command | What real boundary it exercises | When it triggers automatically |
| --- | --- | --- |
| `tools/run_gates.py --e2e [--only=<buckets>]` | Runs `@pytest.mark.contract` + 5 parallel live-stdio E2E buckets in `tests/test_vnext_stdio_e2e.py` (`lifecycle`, `elicitation`, `ui_app`, `archive_recovery`, `student_files`) — offline, `$0` API spend, zero production backdoors | `.githooks/pre-push` on non-`main` code/UI/contract/tools/tests/manifest pushes, and on `refs/tags/v*` tag pushes |
| `pytest -m contract -q` | Policy/invariant contracts, import graph, compartments, prompt/MCP/refusal snapshots, `contracts/` parity, `desktop-compat.json` RFC 8785 JCS parity, TLA+ protocol model, and `ui/sources/browser_test.mjs --dump-fixtures` UI fixture drift guard | PR docs-only lane, and inside `--e2e` / full suite |
| `tools/run_gates.py` | Fast gate: docs/prompt/schema snapshots, `ruff`, `mypy`, compartments, file-size/duplicate/dead-code/complexity ratchets, repo hygiene, pin audit (`<= 18`), tautological-test gate (`tools/check_tautological_tests.py`), and full `pytest` | `.githooks/pre-push` on non-docs `main` pushes; static checks run in PR CI `lint` job, and full `pytest` runs across Linux 3.12–3.15, Windows 4-shard 3.15, and path-filtered macOS 3.15 |
| `tools/run_gates.py --full` | Fast gate plus branch coverage (`>= 83%`), DSH Node tests (`tests/dsh_*.test.mjs`), JS/TS strict typecheck, real-browser Companion UI screen checks (`ESSAY_WRITER_REQUIRE_UI_BROWSER=1 node ui/sources/browser_test.mjs`), and reproducible sdist rebuild + extracted-tree `pytest` | Required (with a fresh stamp) by `tools/tag_release.py` and `refs/tags/v*` tag pushes |
| `ESSAY_WRITER_REQUIRE_UI_BROWSER=1 node ui/sources/browser_test.mjs` | Headless Chromium CDP checks across all Companion UI user-facing screens (Progress & Review, Citations & Sources popover, Writing Sheet save & skip, Draft citation drawer / inline edit / section switch, Archived read-only + Move to Trash, and Empty State) across desktop/narrow × light/dark | PR CI `ui-browser` job, `run_gates.py --full`, and `.github/workflows/release.yml` |
| `tools/release_acceptance.py --wheel-smoke` | Installed-wheel package data, stripped Finder/Explorer `PATH` console-script EOF exit with zero orphans, and live-stdio DB create → restart resume → zero sidecars | CI `artifacts` job and Windows shard 4 |
| `tools/release_acceptance.py --assets-dir dist --tag vX.Y.Z` | Clean-venv wheel + sdist install with `--require-hashes`, `SHA256SUMS` + `desktop-compat.json` verification, stripped-`PATH` live-stdio full compile probe, crash safety, and redacted `support.zip` | Automatically inside `.github/workflows/release.yml` before upload/signing, and available manually on published tags |
| Security & supply-chain CI (`osv-scanner`, `zizmor`, CodeQL, `scorecard`, `reproduce`) | Dependency vulnerability lockfile scan, workflow static audit, SAST, supply-chain scorecard, and reproducible-build hash verification | Automatic on PR, push to `main`, or weekly schedule |

Run Python entrypoints with `./.venv/bin/python` or `uv run python` (pass `--allow-dirty` to `tools/run_gates.py` while iterating on uncommitted edits). See [gates.md](gates.md) for stamp TTL, CI path filters, and `.githooks/pre-push` hook setup.

The whole suite passes on macOS, Linux, and Windows. The terminal-backed tests
need a real terminal (see `tests/pty_support.py`) and skip where the host
refuses a pty. Duration depends on the machine and on how many pty cases run.

## Coverage

```bash
./.venv/bin/python -m pytest -q --cov=essay_writer --cov=camp_cite --cov=decision_model --cov=essay_ui --cov-report=term --cov-fail-under=83
```

CI measures coverage on exactly one matrix cell — Ubuntu with CPython 3.15 (using native PEP 669 `sys.monitoring` branch coverage) —
and enforces a floor of **83%**; the other cells run the plain suite. The run
reports the current total, above the floor; read the CI log for the exact
number, which moves with the code. Configuration lives in `pyproject.toml`:
`[tool.coverage.run]` measures `essay_writer`, `camp_cite`,
`decision_model`, and `essay_ui` (tests are omitted), and
`[tool.coverage.report]` sets `show_missing`, `skip_covered`, and
`fail_under = 83`. Use `--cov-report=term-missing` locally to see the uncovered
lines.

CI runs the suite on Ubuntu, macOS, and Windows, then builds the sdist and
wheel, installs the wheel into a clean environment, extracts the sdist,
requires it to carry every tracked file, builds a wheel from it that must be
byte-identical to the checkout wheel, and runs the suite from the extracted
sdist. From 0.9.19, signing is part of the release flow again. A release is
signed after that artifact run passes. The release workflow repeats the sdist checks before
signing. Releases 0.9.15 through 0.9.18 shipped the wheel, the sdist, and
`SHA256SUMS`. Those releases were not signed. A separate reproduce workflow
rebuilds a published release from its tag with the pinned toolchain and
compares the SHA-256 set. A pull request skips the macOS suite when the diff
does not touch a macOS-sensitive path. The paths and the main-branch rule are
in `docs/gates.md`. A documentation-only pull request also skips the full suite and the artifacts job.

## Layout

| Path | Purpose |
| --- | --- |
| `tests/test_*.py` | One behaviour area per file, named for what it covers. Acceptance-criterion tests label the cases `AC1`, `AC2`, … in the function name and docstring; the label is a stable local id, not a tracker reference. |
| `tests/helpers.py` | Shared builders (`setup_workspace`, `write_standard_pdf`, `json_url_response`, tool calls, result readers). |
| `tests/pty_support.py` | Terminal-backed tests; skipped when no pty is available. |
| `tests/fixtures/` | Synthetic assignments, recorded runs, and logs. No student work. |
| `tests/camp_cite/` | Standalone `camp_cite` referencing tests (alongside `tests/test_mcp_camp_cite.py` for the MCP tool handler). |
| `tests/snapshots/prompts.json` | Frozen composed prompt text. Do not hand-edit; regenerate with `tools/update_prompt_snapshot.py`. |
| `tests/snapshots/mcp_schemas.json` | Frozen MCP tool schema snapshot. Do not hand-edit; regenerate with `tools/update_schema_snapshot.py --write`. |
| `tests/dsh_*.test.mjs` | DeepSeek Harness (`dsh`) Node bridge and launcher tests (`tests/dsh_bridge.test.mjs`, `tests/dsh_launcher.test.mjs`). |

## Contract pins

`tools/pin_audit.py` is a read-only scan of `tests/`. It prints one line per
pin, `file:line | kind | target`, and a count. The kind is `getsource`,
`docstring`, `source-string`, `test-of-test`, or `filename-pin`. It detects
both Python (`.py`) and frontend source-string pins (`.ts`, `.tsx`, `.js`,
`.mjs`, `.css` under `ui/`). Passing
`--max-pins N` fails with exit 1 if the total count exceeds `N`; CI and
`tools/run_gates.py` enforce that ceiling.

```bash
python tools/pin_audit.py
```

When a change touches a file that has a pin, replace that pin with an
assertion on the observable artifact: the tool reply, the student text, the
docx, the file on disk, or the saved state. Do not add a new
`inspect.getsource` pin. Run `python tools/pin_audit.py` for the current
count. The count must not rise; replacing a pin with an observable assertion
is how it falls.

## Runtime and quarantine

CI runs pytest with `--durations=25`. The 25 slowest tests are printed at
the end of each test job. A flaky test is fixed, or it is listed here with
an issue. The suite does not retry a failure. The quarantine list is empty.

Linear-time and ReDoS regression guards must measure CPU time with
`time.process_time()` and enforce a ceiling of at least `0.5s` (`1.0s` for
multi-pass 50k–100k scans), never tight wall-clock cutoffs like `< 0.05s` or
`< 0.1s`, because CI runs 4 parallel `pytest -n 4` workers across 4 Python
versions on shared runners. `tests/test_security_and_ownership_contracts.py`
enforces that floor.

A test that needs a real terminal uses the `requires_pty` fixture and skips
when the host has no pty. CI fails that skip instead of hiding it. No test
calls `ps`. Network tests stub the socket; they do not open one.

Keep the policy ratchets even when the report lists them: the import graph,
the ban on `PYTEST_CURRENT_TEST` under `src/`, the public-address scan,
`test_captured_material.py`, the skill-version tests, and the prompt snapshot.
If a rule string changes intentionally, update the snapshot with
`tools/update_prompt_snapshot.py` and review the snapshot diff like source.

Test files are named for the behaviour they cover. The `AC1`, `AC2`, … labels in
some function names and docstrings are stable local acceptance-criterion ids;
they are not tracker references. Private ticket and PR references were removed
from the test docstrings before the 0.3.1 release.

## Plymouth Cite Them Right

Plymouth Cite Them Right is the Harvard style (`harvard_ctr`) in `docs/referencing-harvard.md`
— alongside `apa7` and `harvard_au` (`unsw_harvard` alias) in the bundled 3-style
`camp_cite` engine (`src/camp_cite/styles/`).
There is no separate Plymouth style to switch on, so a brief or a course page
that names it is not asking for a product feature that is missing. A missing
Plymouth switch is not a product gap. The wording stays internal: the Word file
does not print it and the essay does not announce its referencing method.

## vNext suites and layer guardrails

The sole 8-tool layered core (`domain/`, `store/`, `engine/`, `mcp/` — 7 writer tools including standalone `camp_cite` + 1 isolated reviewer tool) is verified by dedicated end-to-end, angry-path, and unit suites alongside shared-library, security, privacy, installer, and contract tests:

- `tests/test_vnext_domain_ir_and_stylometry.py` — pure `ManuscriptIR` schemas, Micro Writing Sheet scaling, sliding-window stylometric/anti-template audits, student-voice anti-inflation checks, and lossless pack/markdown codecs.
- `tests/test_vnext_sequence_db_and_gates.py` — single-file `sequence.db` durability (`journal_mode=DELETE`, zero lingering `-wal`/`-shm`/`-journal` sidecars), SQLite-level read-only reviewer enforcement, crash-safe `pending_tx`, non-DB folder ignoring, and the unified 4-group gate pipeline.
- `tests/test_vnext_fsm_and_compiler.py` — 5-phase FSM transitions, fresh 1-section context slices, multi-day shutdown resume, central confirmation middleware (`elicitation/create` Form mode + chat fallback), read-only reviewer sealing, and deterministic `.docx`/findings/comments/provenance/`<module>-evidence-map.html` compilation.
- `tests/test_vnext_mcp_surface.py` — exact 7+1 tool counts, `<6 KB` startup instructions, JSON Schema `outputSchema` validation, reviewer seat isolation, plain-English error hygiene, and zero-terminal `essay_system` actions (including mode-`0600` redacted support bundles).
- `tests/test_vnext_consolidation_and_guardrails.py` & `tests/test_elicitation_protocol.py` — single-database writing-sheet import and Voice Anchor blending into `sequence.db`, unified pending-transaction lifecycle coverage (`confirm_mw.py`, `transactions.py`, `tx_snapshots.py`), `confirm_mw` already-pruned callback safety, dual-era `2025-11-25` Form Elicitation & `2026-07-28` MRTR protocol, popup field sanitization, and non-string action guards (`mcp/elicitation.py`), and `diagnostics/vnext_health.py` + `diagnostics/pack_backup.py` `sequence.db` integration.
- `tests/test_vnext_real_pdf_harvard_and_gates.py` — real local PDF text extraction, Cite Them Right Harvard citation rendering, and deterministic gate checks.
- `tests/test_vnext_student_stops_and_ux.py` — 3–4 student confirmation stops (Stop 1 plan approval, Stop 2 optional missing-PDF pause, Stop 3 Micro Writing Sheet or skip, Stop 4 reviewed-draft compile approval), live MCP Form Elicitation with durable fallback, and plain-English error hygiene.
- `tests/test_vnext_single_db_cutover.py` — zero legacy tracking files on vNext lifecycles, non-DB folders ignored and skipped safely without mutation, native `sequence.db` backups, and pre-update notices.
- `tests/test_vnext_sole_default_and_hardening.py` — bare `essay-writer` / `essay-writer --reviewer` default 8-tool launch (7 writer tools + 1 isolated reviewer tool, plus `--vnext` aliases), legacy-safe zero-`.drafts/` archive/unarchive, verified `pending_tx` backup restore without instant-overwrite shortcuts, and early section preview staging refusal before Stop 1 / Stop 2.
- `tests/test_vnext_stdio_e2e.py` — live 2-process stdio E2E workflow over bare `python -m essay_writer` and `python -m essay_writer --reviewer` (plus `--vnext` alias verification), split into 5 parallel buckets (`lifecycle`, `elicitation`, `ui_app`, `archive_recovery`, `student_files`) exercised by `tools/run_gates.py --e2e`, and mirrored by the installed-wheel default stdio smoke check (`tools/release_acceptance.py --wheel-smoke`) in `.github/workflows/ci.yml`.
- `tests/test_vnext_e2e_angry_paths.py` — 4 high-risk student failure & recovery journeys over `dispatch_writer_tool` / `dispatch_reviewer_tool` (messy Mac-copy writing sheet + bare citation recovery + Documents copy, independent reviewer FAIL → revise → re-review PASS → compile, version-2 clone + stale confirmation/approval recovery, and corrupt PDF + retracted source recovery).
- `tests/camp_cite/` and `tests/test_mcp_camp_cite.py` — 3-style referencing engine (`harvard_ctr`, `apa7`, `harvard_au` / `unsw_harvard`), `.docx` checks/conversions, output confinement, and opt-in metadata lookup caps.
- `tests/test_snowball_and_backfill.py` — consolidated OpenAlex parsing (`openalex_parse.py`), bounded concurrent missing-abstract backfill (`abstract_backfill.py`), and citation snowballing/ranking (`snowball.py`, `snowball_rank.py`).
- `tests/test_decision_model.py`, `tests/test_decision_client_transport.py`, `tests/test_decision_rerank.py`, `tests/test_claim_audit_cache.py`, `tests/test_claim_audit_text_lane.py`, `tests/test_claim_audit_visual_lane.py`, `tests/test_plan_audit_semantic.py`, and `tests/test_calibrate_decisions.py` — portable stdlib `decision_model` runtime/cache/transport rules, Phase 2 reranking, Stop 1 & Phase 4 semantic auditing, and offline calibration helpers.
- `tests/test_essay_ui_sources.py`, `tests/test_essay_ui_activity.py`, `tests/test_mcp_ui_sources.py`, `tests/test_manual_citations.py`, `tests/test_ui_writing_sheet.py`, `tests/test_ui_draft.py`, `tests/test_ui_draft_free_edit.py`, `tests/test_ui_delete_archived.py`, and `tests/test_ui_browser_harness.py` — Companion MCP App UI view models, 8 app-only tools (including the two Sources tools `essay_ui_source_set_title_casing` and `essay_ui_source_set_manual_citation`, plus `essay_ui_draft_save_section`), compiled HTML resource loading, manual-citation sidecar and double-locked Lean partitioning, interactive Writing Sheet persistence/skip staging, citation-locked Draft sentence editing, free-edit section saves, human-only archived-essay Move to Trash confirmation, and the real-browser CDP harness (`ui/sources/browser_test.mjs`, including the `--dump-fixtures` UI fixture drift guard). When modifying `ui/sources/`, run `npm run typecheck && npm run build`, `node ui/sources/build.mjs --check`, and `ESSAY_WRITER_REQUIRE_UI_BROWSER=1 node ui/sources/browser_test.mjs`.
- `tests/test_evidence_map.py`, `tests/test_add_pdf.py`, and `tests/test_shared_contracts.py` — private local `<module>-evidence-map.html` rendering, atomic mid-draft `essay_research(action="add_pdf")` verification/append, and canonical `contracts/` (`openrouter-policy.json`, `i18n-shared.json`, `security-vectors.json`) parity checks.
- `docs/specs/workflow_protocol.tla`, `docs/specs/workflow_protocol.cfg`, `tools/check_protocol_model.py`, and `tests/test_protocol_blueprint_contract.py` — formal TLA+ workflow protocol blueprint (Stops 1–4, `pending_tx` kinds, out-of-band `.pending-rollforward`, `.pending-module-delete`, and `.pending-chat-fallback` ledgers, hash bindings, elicitation vs. chat fallback, reviewer-only verdict sealing, archive immutability, V1→V2 roll-forward, and backup restore), exhaustive zero-dependency stdlib BFS model checker over 7 safety invariants, and AST drift-sync guard against live `fsm_models.py`, `transactions.py`, `confirm_mw.py`, and `tx_fallback.py`.

Permanent `@pytest.mark.contract` architectural guardrails in `tests/test_import_graph.py` lock the downward layer boundaries (`domain/` zero-I/O leaf, `sqlite3` owned solely by `store/sequence_db.py` in `DELETE` mode, `store/` free of `engine/`/`mcp/`, `engine/` free of MCP/server imports, `mcp/` free of `sqlite3`/`docx`/`pypdfium2` and unneeded server-initiated or legacy MCP method strings, zero retired legacy 10-stage modules remaining in `src/essay_writer/`, and empty `CYCLE_BREAKERS`/`MUTUAL_PAIRS`).

## Writing a test

- Every behaviour change lands with a test; a bug fix lands with a regression
  test that fails before the fix.
- Add new tests to the feature's existing test module rather than creating new
  chronological PR, wave, polish, or fix bucket files (`test_pr*`,
  `test_wave*`, `*_polish.py`, `*_fixes.py`).
- Reuse shared builders in `tests/helpers.py` instead of copy-pasting local
  workspace, PDF, or URL stub helpers:
  `setup_workspace(tmp_path, monkeypatch, isolate_home=...)`,
  `write_standard_pdf(folder, rel, pages)`, and
  `json_url_response(url, payload, status=..., headers=...)`.
- Assert the observable result: the tool's returned dict, the file it wrote, the
  Word XML it produced. Do not assert on log lines or private helper names
  unless the name is the published contract.
- Keep tests deterministic. No network in tests; the fixtures are local.
- When stubbing `Path.stat()`, wrap or delegate from the real `os.stat_result`
  (preserving `st_mode`) rather than hand-rolling a partial fake object: Python
  3.12–3.13 `Path.is_file()` reads `st_mode` via `Path.stat()`, whereas Python
  3.14–3.15 does not.
- When checking URLs in tests or helpers, parse the hostname with
  `urllib.parse.urlsplit(url).hostname == ...` rather than substring checks like
  `"host" in url` so CodeQL URL-sanitization checks stay green.
- Prefer one test per behaviour over one test per branch. A test with no
  assertion is a bug.
