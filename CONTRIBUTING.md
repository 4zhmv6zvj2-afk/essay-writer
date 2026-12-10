# Contributing

Essay Writer is a source-available distribution maintained by one person. The repository is public so users and operators can inspect what runs on their machine and verify releases, rather than as a community-governed project.

## What kind of help is useful

- **Bug reports** with a minimal reproduction (the primary supported channel).
- **Security reports** submitted privately through the channel in [SECURITY.md](SECURITY.md).
- **Small, focused fixes** after an issue confirms the bug. Unsolicited feature pull requests are likely to be closed because there is no public roadmap or review bandwidth for them.
- **No student work or secrets.** Never include real essays, drafts, or API keys in issues or pull requests; use `tests/fixtures/` or minimal synthetic examples instead.

## Setup

Requires Python 3.12 or newer on macOS or Linux. Install dependencies and developer tools with `uv`:

```bash
uv sync --extra dev
# Or offline inside a fresh worktree when the lockfile is unchanged:
uv sync --frozen --offline --extra dev
```

Run all local verification gates before sending a change:

```bash
uv run pytest
uv run pytest -m contract -q
uv run ruff check src tests tools .cursor/skills/verify-essay-writer/scripts/verify-essay-writer
uv run ruff format --check --force-exclude src tests tools .cursor/skills/verify-essay-writer/scripts/verify-essay-writer
uv run mypy src
uv run python tools/generate_docs.py --check
uv run python tools/update_prompt_snapshot.py --check
uv run python tools/check_repo_hygiene.py
uv run pytest --cov=essay_writer --cov-report=term
```

CI requires the test suite to pass with at least 85% coverage on Ubuntu. Terminal-backed tests require a real PTY and skip automatically in environments that disallow one; see [docs/testing.md](docs/testing.md).

## Tests

New behaviour and bug fixes require tests (including regression tests for fixes). A few contract tests inspect helper source with `inspect.getsource`, so if you move a helper, update its pin while preserving the behaviour check. Regenerate prompt snapshots with `tools/update_prompt_snapshot.py` rather than editing them by hand; see [docs/testing.md](docs/testing.md) for layout and snapshot details.

## Sending a change

- Keep changes small and clearly explained.
- CI runs on every push and pull request; never add `[skip ci]` to a commit touching code, workflows, or tests.
- Run the verification gates above and include the results.
- Never commit secrets, API keys, or student files, and never rewrite published history or force-push tags.

## Where things live

- [ARCHITECTURE.md](ARCHITECTURE.md): package layout, module map, and stage flow.
- [HISTORY.md](HISTORY.md): background on the initial public import.
- [docs/runbook.md](docs/runbook.md): five-minute release check, student support bundle, and immutable-release recovery.

Lockfiles and entry points: `uv.lock` is the developer lockfile, `requirements-ci.txt` pins CI, `requirements-build.txt` pins build tools, and `requirements-runtime.txt` pins runtime dependencies for manual installs. Root `first_run.py` is the pre-install bootstrap, while `essay_writer/first_run.py` holds the installed setup logic.

## If you hit a bug

Open an issue containing:

- Output from `essay-writer --health` (including `build_commit`).
- Your Python version, OS, and install method (`uv sync` or `pip`).
- Whether `ESSAY_WRITER_DEBUG=1` was enabled, along with the zip from `essay-writer --debug-export` if available.
- The tool name, arguments, and smallest reproduction with all secrets removed.

## Releases

Releases are cut in two passes as a tag `vX.Y.Z` on a commit where `pyproject.toml`, `src/essay_writer/__init__.py`, `uv.lock`, and `CHANGELOG.md` agree on the version (along with the artifact filenames in `README.md`).

Before tagging:

1. Run `uv lock` so `uv.lock` updates to the new version and any dependency bumps.
2. Update the release artifact names and `git checkout` tag in `README.md`.
3. Rename `## Unreleased` in `CHANGELOG.md` to the new version heading and date.
4. Run `python tools/check_release_version.py --tag vX.Y.Z`, `pytest`, `ruff check`, `ruff format --check`, `mypy`, and `uv lock --check`.

Tests import `essay_writer.__version__` directly instead of hardcoding version strings, and `check_release_version.py` catches stale lockfile or changelog headings before tagging.

To publish, push the tag, create a **draft** GitHub release for it, and dispatch the Release workflow with that tag. The workflow rebuilds twice with pinned tooling and `SOURCE_DATE_EPOCH`, verifies identical hashes, runs tests from the sdist, and signs and attests artifacts on the draft. Publish the draft only after the workflow succeeds, because immutable releases reject uploads after publication.

This project is distributed as source for Essay Bot in Grok Bot and Antigravity App. There is no PyPI release; install from a clone with `python -m pip install -e .`.
