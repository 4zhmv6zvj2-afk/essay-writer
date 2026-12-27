# Contributing

Essay Writer is a source-available distribution maintained by one person. The repository is public so users and operators can inspect what runs on their machine and verify releases, rather than as a community-governed project.

## What kind of help is useful

- **Bug reports** with a minimal reproduction (the primary supported channel).
- **Security reports** submitted privately through the channel in [SECURITY.md](SECURITY.md).
- **Small, focused fixes** after an issue confirms the bug. Unsolicited feature pull requests are likely to be closed because there is no public roadmap or review bandwidth for them.
- **No student work or secrets.** Never include real essays, drafts, or API keys in issues or pull requests; use `tests/fixtures/` or minimal synthetic examples instead.

## Setup

Requires Python 3.12 or newer on macOS, Windows 10/11, or Linux. Install dependencies and developer tools with `uv`:

```bash
uv sync --extra dev
# Or offline inside a fresh worktree when the lockfile is unchanged:
uv sync --frozen --offline --extra dev
```

Run all local verification gates before sending a change (or run the single fast gate `uv run python tools/run_gates.py --allow-dirty`):

```bash
uv run pytest
uv run pytest -m contract -q
uv run ruff check src tests tools
uv run ruff format --check --force-exclude src tests tools
uv run mypy src
uv run python tools/generate_docs.py --check
uv run python tools/update_prompt_snapshot.py --check
uv run python tools/update_schema_snapshot.py --check
uv run python tools/check_compartments.py
uv run python tools/check_file_sizes.py
uv run python tools/check_duplicates.py
uv run python tools/check_dead_code.py
uv run python tools/check_complexity.py
uv run python tools/check_repo_hygiene.py
uv run python tools/pin_audit.py --max-pins 18
uv run pytest --cov=essay_writer --cov=camp_cite --cov=decision_model --cov=essay_ui --cov-report=term
```

When changing anything under `ui/sources/`, also run `npm run typecheck && node build.mjs --check` inside `ui/sources/`.

CI requires the test suite to pass with at least 83% coverage on Ubuntu. Terminal-backed tests require a real PTY and skip automatically in environments that disallow one; see [docs/testing.md](docs/testing.md).

## Tests

New behaviour and bug fixes require tests (including regression tests for fixes). A few contract tests inspect helper source with `inspect.getsource`, so if you move a helper, update its pin while preserving the behaviour check. Regenerate prompt snapshots with `tools/update_prompt_snapshot.py` rather than editing them by hand; see [docs/testing.md](docs/testing.md) for layout and snapshot details.

## Sending a change

- Keep changes small and clearly explained.
- CI runs on every push and pull request; never add `[skip ci]` to a commit touching code, workflows, or tests.
- Run the verification gates above and include the results.
- Never commit secrets, API keys, or student files, and never rewrite published history or force-push tags.

## Where things live

- [ARCHITECTURE.md](ARCHITECTURE.md): package layout, module map, and 5-phase flow.
- [HISTORY.md](HISTORY.md): background on the initial public import.
- [docs/runbook.md](docs/runbook.md): five-minute release check, Pre-Release Quick-Scan Check, student support bundle, and immutable-release recovery.

Lockfiles and entry points: `uv.lock` is the developer lockfile, `requirements-ci.txt` pins CI, `requirements-build.txt` pins build tools, and `requirements-runtime.txt` pins runtime dependencies for manual installs. Root `first_run.py` (with `bootstrap.sh` on macOS/Linux and `bootstrap.ps1` on Windows) is the pre-install bootstrap, while `src/essay_writer/install/first_run.py` holds the installed setup logic.

## If you hit a bug

Open an issue containing:

- Output from `essay-writer --health` (including `build_commit`).
- Your Python version, OS, and install method (Antigravity App, DeepSeek Harness / `dsh`, Grok Bot, `./bootstrap.sh`, `bootstrap.ps1`, `uv sync`, or hash-pinned `pip`).
- `support.zip` from `essay_system(action="support_bundle")` or `essay-writer --support-bundle` (the CLI flag omits `sequence-snapshot.json`; plus the essay/sequence ID and phase/step you were on).
- Optionally, whether `ESSAY_WRITER_DEBUG=1` was enabled, along with the redacted zip from `essay-writer --debug-export` if available.
- The tool name, arguments, and smallest reproduction with all secrets removed.

## Releases

Releases are cut in two passes as a tag `vX.Y.Z` on a commit where `pyproject.toml`, `src/essay_writer/__init__.py`, `uv.lock`, and `CHANGELOG.md` agree on the version (along with the artifact filenames in `README.md`).

Before tagging:

1. Run `uv lock` so `uv.lock` updates to the new version and any dependency bumps.
2. Update the release artifact names and `git checkout` tag in `README.md`.
3. Rename `## Unreleased` in `CHANGELOG.md` to the new version heading and date.
4. Run `python tools/check_release_version.py --tag vX.Y.Z`, `pytest`, `ruff check`, `ruff format --check`, `mypy`, and `uv lock --check`.
5. Run the five-minute release check and Pre-Release Quick-Scan Check in [docs/runbook.md](docs/runbook.md).

### Pre-Release Quick-Scan Check

1. Check the GitHub repository description and topics match the current product.
2. Check `README.md` *At a Glance* and `ARCHITECTURE.md` match any new capabilities.
3. Before minor or major releases, run a zero-context docs-only review (giving a fresh reader or AI only `README.md`, `docs/`, and the repo description — no `src/` code) before tagging.

Note that `tests/test_docs_truth.py` runs automatically inside `release.yml` (via `python -m pytest -q`) to catch mechanical drift.

Tests import `essay_writer.__version__` directly instead of hardcoding version strings. `check_release_version.py` checks `pyproject.toml`, `uv.lock`, the newest release heading in `CHANGELOG.md`, the optional `--tag`, and—when present—`src/essay_writer/__init__.py`, `package.json`, `server.json`, `ui/sources/package.json`, `ui/sources/package-lock.json`, and `ui/sources/src/main.ts` (it does not parse `README.md`).

To publish, push the tag, create a **draft** GitHub release for it, and dispatch the Release workflow with that tag. The workflow rebuilds twice with pinned tooling and `SOURCE_DATE_EPOCH`, verifies identical hashes, runs tests from the sdist, and signs and attests artifacts on the draft. Publish the draft only after the workflow succeeds, because immutable releases reject uploads after publication.

Published releases ship on GitHub and PyPI (`essay-writer-mcp`); for development, install from a clone with `uv sync --extra dev` (or hash-pinned `python -m pip install --require-hashes -r requirements-build.txt -r requirements-runtime.txt && python -m pip install --no-build-isolation --no-deps -e .`).
