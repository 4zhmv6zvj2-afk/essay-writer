# Repository guide

- Architecture, modules, and 5-phase flow: [ARCHITECTURE.md](ARCHITECTURE.md)
- Contributing, setup, and full gate commands: [CONTRIBUTING.md](CONTRIBUTING.md)
- Test layout, fixtures, snapshots, and pin audit: [docs/testing.md](docs/testing.md)
- Local gate script and CI path filters: [docs/gates.md](docs/gates.md)
- Diagnostics, live logs, and triage tools: [docs/runbook.md](docs/runbook.md)
- Review-time judgement standards: [CODING_STANDARDS.md](CODING_STANDARDS.md)

## Worktree setup and fast checks

- Bootstrap a fresh worktree offline in ~70ms: `[ -x .venv/bin/python ] || uv sync --frozen --offline --extra dev`.
- Fast repo-wide policy/contract checks: `.venv/bin/python -m pytest -m contract -q`.
- Full local fast gate (docs, snapshot, ruff, format, mypy, repo hygiene, pin ceiling, pytest): `.venv/bin/python tools/run_gates.py --allow-dirty`.

## High-impact couplings

- `tests/conftest.py`: `autouse=True` fixtures affect every test; write test dirs under a `tmp_path` subdirectory, preserve `HOME` env overrides, and run unrelated modules (`test_durable_state.py`, `test_install_hardening.py`, `test_vnext_student_stops_and_ux.py`) or the full suite after changes.
- `src/essay_writer/prompts/` and `src/essay_writer/mcp/server_vnext.py` (plus `src/essay_writer/install/antigravity_plugin.py` and `src/essay_writer/install/setup.py`): regenerate snapshots (`tools/update_prompt_snapshot.py --write`) and docs (`tools/generate_docs.py --write`), then run `pytest -m contract -q`.
- `src/essay_writer/` imports: `tests/test_import_graph.py` enforces exact `INTENTIONAL_LAZY_IMPORTS` and `INTENTIONAL_EXTERNAL_LAZY_IMPORTS` allowlists (`CYCLE_BREAKERS` and `MUTUAL_PAIRS` are empty); update or shrink them when changing deferred imports.
- Refusals (`workspace/confirm.py:refuse`): sync new or changed refusal codes and `next` text with `docs/refusals.md` and run `pytest tests/test_refusals.py -q`.
- MCP tool parameters: when tightening a tool's required parameters (such as `action`, `ir_sha256`, `tx_id`, or `confirm`), check `.github/workflows/ci.yml` (the wheel-install smoke test) and `tools/release_acceptance.py` in addition to `tests/`.
- Root files and distribution: add any new tracked root file to `MANIFEST.in` so the sdist test job carries it.
- Tracked-file hygiene: use RFC-reserved test email domains (`example.com`, `example.org`, `example.invalid`) and documented placeholder paths (`student`, `example`, `alice`, `bob`, `user`, `you`).
