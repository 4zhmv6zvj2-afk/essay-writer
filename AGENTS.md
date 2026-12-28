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

- Bootstrap a fresh worktree offline (~70ms): `[ -x .venv/bin/python ] || uv sync --frozen --offline --extra dev`
- Fast policy and contract checks: `.venv/bin/python -m pytest -m contract -q`
- Full local fast gate (prints exact fix commands on failure): `.venv/bin/python tools/run_gates.py --allow-dirty`

## High-impact boundaries (not caught by fast gate alone)

- **Maintainer approval boundaries:** Never widen `ALLOWED_COMPARTMENT_EDGES` (`tools/check_compartments.py`), raise `MAX_TOTAL_SRC_LINES`, or exceed the 450-line new-file cap / add a size exemption (`CODING_STANDARDS.md` §7) without explicit maintainer approval.
- **Shared cross-platform contracts (`contracts/`):** `openrouter-policy.json`, `i18n-shared.json`, `security-vectors.json`, `camp-cite-schema.json`, `client-responses.json`, and `refusals.json` are the sole editable Core-owned sources of truth shipped via `MANIFEST.in`. Accompany any breaking MCP tool, refusal-code, or `--ui-*` token rename/removal with a version bump and changelog note.
- **Non-local CI and release checks:** When tightening required MCP tool parameters, also check `.github/workflows/ci.yml` (wheel smoke test) and `tools/release_acceptance.py`. Add any new tracked root file to `MANIFEST.in` so the sdist job carries it.
- **`tests/conftest.py`:** `autouse=True` fixtures affect every test; keep test directories under a `tmp_path` subdir, preserve `HOME` overrides, and run unrelated modules (`test_durable_state.py`, `test_install_hardening.py`, `test_vnext_student_stops_and_ux.py`) or the full suite after changes.
- **Companion UI (`ui/sources/`):** Follow [docs/ui-style.md](docs/ui-style.md) (`--ui-*` tokens, light/dark parity, `ui/sources/src/i18n.ts`), rebuild `src/essay_ui/assets/sources.html` via `npm run build` and `npm run typecheck` inside `ui/sources/`, and verify with `ESSAY_WRITER_REQUIRE_UI_BROWSER=1 node ui/sources/browser_test.mjs`.
