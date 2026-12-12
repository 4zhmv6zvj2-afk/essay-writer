# Repository guide

- Architecture, modules, and stage flow: [ARCHITECTURE.md](ARCHITECTURE.md)
- Contributing, setup, and full gate commands: [CONTRIBUTING.md](CONTRIBUTING.md)
- Test layout, fixtures, snapshots, and pin audit: [docs/testing.md](docs/testing.md)
- Local gate script and CI path filters: [docs/gates.md](docs/gates.md)

## Worktree setup and fast checks

- If `.venv/` is absent in a fresh worktree, bootstrap offline in ~70ms: `uv sync --frozen --offline --extra dev`.
- Fast repo-wide policy/contract checks: `.venv/bin/python -m pytest -m contract -q`.
- Full local fast gate (docs, snapshot, ruff, format, mypy, repo hygiene, pin ceiling, pytest): `.venv/bin/python tools/run_gates.py --allow-dirty`.

## High-impact couplings

- `tests/conftest.py`: `autouse=True` fixtures affect every test; never write directories into raw `tmp_path` or shadow `HOME` env overrides, and run unrelated modules (`test_durable_state.py`, `test_install_hardening.py`, `test_student_chat_paths.py`) or the full suite after changes.
- `src/essay_writer/prompts/` and `src/essay_writer/stages/stage_llm.py`: regenerate snapshots (`tools/update_prompt_snapshot.py`) and docs (`tools/generate_docs.py`), then run `pytest -m contract -q`.
- Root files and distribution: add any new tracked root file to `MANIFEST.in` so the sdist test job carries it.
- Tracked-file hygiene: use RFC-reserved test email domains (`example.com`, `example.org`, `example.invalid`) and documented placeholder paths (`student`, `example`, `alice`, `bob`, `user`, `you`).
