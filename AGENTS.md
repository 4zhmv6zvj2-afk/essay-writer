# Repository guide

- Architecture, modules, and 5-phase flow: [ARCHITECTURE.md](ARCHITECTURE.md)
- Contributing, setup, and full gate commands: [CONTRIBUTING.md](CONTRIBUTING.md)
- Test layout, fixtures, snapshots, and pin audit: [docs/testing.md](docs/testing.md)
- Local gate script and CI path filters: [docs/gates.md](docs/gates.md)
- Diagnostics, live logs, and triage tools: [docs/runbook.md](docs/runbook.md)
- Review-time judgement standards: [CODING_STANDARDS.md](CODING_STANDARDS.md)
- UI visual style, tokens, and build rules: [docs/ui-style.md](docs/ui-style.md)
- Companion MCP App UI tour and screenshots: [docs/companion-ui.md](docs/companion-ui.md)

## Worktree setup and fast checks

- Bootstrap a fresh worktree offline in ~70ms: `[ -x .venv/bin/python ] || uv sync --frozen --offline --extra dev`.
- Fast repo-wide policy/contract checks: `.venv/bin/python -m pytest -m contract -q`.
- Full local fast gate (docs, snapshot, schemas, ruff, format, mypy, compartments, file sizes, duplicates, dead code, complexity, repo hygiene, pin ceiling, pytest): `.venv/bin/python tools/run_gates.py --allow-dirty`.

## High-impact couplings

- `tests/conftest.py`: `autouse=True` fixtures affect every test; write test dirs under a `tmp_path` subdirectory, preserve `HOME` env overrides, and run unrelated modules (`test_durable_state.py`, `test_install_hardening.py`, `test_vnext_student_stops_and_ux.py`) or the full suite after changes.
- `src/essay_writer/prompts/`, `src/essay_writer/mcp/schemas.py`, `src/essay_writer/runtime/mcp_schemas.json`, and `src/essay_writer/mcp/server_vnext.py` (plus `src/essay_writer/install/antigravity_plugin.py` and `src/essay_writer/install/setup.py`): regenerate snapshots (`tools/update_prompt_snapshot.py --write` and `tools/update_schema_snapshot.py --write`) and docs (`tools/generate_docs.py --write`), then run `pytest -m contract -q`.
- `src/essay_writer/` imports: `tests/test_import_graph.py` enforces exact `INTENTIONAL_LAZY_IMPORTS` and `INTENTIONAL_EXTERNAL_LAZY_IMPORTS` allowlists (`CYCLE_BREAKERS` and `MUTUAL_PAIRS` are empty); update or shrink them when changing deferred imports.
- Compartment borders (`tools/check_compartments.py`): enforces default-deny compartment imports, 3-way host plugin quarantine, external `install(core)` seams, zero dynamic import backdoors, JS/TS file locations, shared UI host-neutrality, atomic-write single-ownership (`ALLOWED_DIRECT_FILE_WRITES`), and orphan-module detection (`ALLOWED_ENTRY_MODULES`); `ALLOWED_COMPARTMENT_EDGES` may shrink, never widen without explicit user approval.
- File size, duplicate, dead-code, and complexity ratchets (`tools/check_file_sizes.py`, `tools/check_duplicates.py`, `tools/check_dead_code.py`, `tools/check_complexity.py`): cap new non-excluded `src/` Python files at `<= 450` non-blank lines (comments count toward the limit), pin existing oversized modules in a strict downward-only `LEGACY_FILE_CEILINGS` map, cap total non-excluded `src/` Python non-blank lines at the `MAX_TOTAL_SRC_LINES` (`160,000`) upper circuit-breaker ceiling (raising requires explicit maintainer approval; no stale-downward error when below ceiling), pin normalized AST duplicate blocks in `LEGACY_DUPLICATE_GROUPS`, pin unreferenced `src/` symbols in `LEGACY_UNUSED_SYMBOLS`, and enforce downward-only function complexity (`<= 20`), statement-count (`<= 80`), and nested-ternary (`0` new, legacy counts pinned in `LEGACY_NESTED_TERNARIES`) ratchets in `LEGACY_COMPLEX_FUNCTIONS`, `LEGACY_LONG_FUNCTIONS`, and `LEGACY_NESTED_TERNARIES` (lower or remove stale ratchet entries in the same change). For a rare new file that genuinely belongs above 450 non-blank lines as a single cohesive unit (such as a flat translation/data table or tightly coupled engine where splitting hurts readability), stop and ask for explicit maintainer approval before exceeding the cap or adding an exemption rather than forcing an awkward split.
- Refusals (`workspace/confirm.py:refuse`): sync new or changed refusal codes and `next` text with `docs/refusals.md` and run `pytest tests/test_refusals.py -q`.
- MCP tool parameters: when tightening a tool's required parameters (such as `action`, `ir_sha256`, `tx_id`, or `confirm`), check `.github/workflows/ci.yml` (the wheel-install smoke test) and `tools/release_acceptance.py` in addition to `tests/`.
- Pinned downstream contracts: external MCP hosts and companion desktop apps may pin `tests/snapshots/mcp_schemas.json`, `docs/refusals.md`, and `docs/ui-style.md`; accompany any breaking tool, refusal-code, or `--ui-*` token rename/removal with a version bump and changelog note.
- Root files and distribution: add any new tracked root file to `MANIFEST.in` so the sdist test job carries it.
- Shared cross-platform contracts (`contracts/`): `contracts/openrouter-policy.json`, `contracts/i18n-shared.json`, and `contracts/security-vectors.json` are Core-owned single sources of truth shipped via `MANIFEST.in`; update the canonical contract file and run `pytest -m contract -q` whenever shared policy, localization rules, or security test vectors change.
- Protocol blueprint (`docs/specs/workflow_protocol.tla`, `tools/check_protocol_model.py`): whenever `Phase`, `execute_confirmed_payload` `kind` branches, or the `.pending-rollforward`, `.pending-module-delete`, and `.pending-chat-fallback` ledger directories change, sync `docs/specs/workflow_protocol.tla` and `tools/check_protocol_model.py` and pass `pytest -m contract -q`.
- Companion UI (`ui/sources/`): follow [docs/ui-style.md](docs/ui-style.md) — reuse `--ui-*` tokens from `ui/sources/src/styles.css` (do not hardcode hex palettes or drop `[data-theme="dark"]`), route copy through `ui/sources/src/i18n.ts`, rebuild `src/essay_ui/assets/sources.html` with `npm run build` (and `npm run typecheck`) inside `ui/sources/`, then run `pytest tests/test_essay_ui_sources.py tests/test_essay_ui_activity.py tests/test_mcp_ui_sources.py tests/test_ui_writing_sheet.py tests/test_ui_draft.py tests/test_ui_draft_free_edit.py tests/test_ui_delete_archived.py -q`.
- Tracked-file hygiene: use RFC-reserved test email domains (`example.com`, `example.org`, `example.invalid`) and documented placeholder paths (`student`, `example`, `alice`, `bob`, `user`, `you`).
- Minimal comments (`CODING_STANDARDS.md` §5): make code self-explanatory first (clear names, small helpers, typed structures); add a `#` comment only for tool directives (`# noqa`, `# type: ignore`, `# pragma: no cover`) or unavoidable external constraints (spec/OS/ReDoS quirks)—no narration or section banners.
