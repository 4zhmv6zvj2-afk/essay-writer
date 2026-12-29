# Local gates

`tools/run_gates.py` runs the checkout checks CI runs. A clean pass writes a stamp into the git directory (`git rev-parse --git-dir` / `gate-stamp.json`), never into the worktree. `tools/tag_release.py` creates an annotated tag only when that stamp is a fresh full pass for this commit on `main`. `--allow-branch` is the maintainer exception for any other branch. It does not run the gate, and it does not push.

Use the project interpreter (`uv run python` or `.venv/bin/python`) so ruff, mypy, and pytest match the project toolchain. For what each gate mode, smoke check, and security workflow exercises, see the single test-map table in [testing.md](testing.md).

```bash
uv run python tools/run_gates.py --e2e --allow-dirty
uv run python tools/run_gates.py
uv run python tools/run_gates.py --full
uv run python tools/tag_release.py vX.Y.Z --dry-run
```

`vX.Y.Z` is the tag you are about to create. It has to match the version in `pyproject.toml`. `--dry-run` does not create the tag.

`--allow-dirty` runs `--e2e` or the fast gate on a dirty tree and does not write a stamp. `--json` prints a machine-readable result on stdout.

`--full` runs the `pytest` step once with branch coverage (`--cov-fail-under=83`, with `-n auto --dist=worksteal` when `pytest-xdist` is installed) in the current interpreter—matching CI's Python 3.15 `sys.monitoring` coverage cell—then runs `dsh_node`, `js_typecheck`, `ui_browser` (`ESSAY_WRITER_REQUIRE_UI_BROWSER=1 node ui/sources/browser_test.mjs`), and finally adds the `sdist` job from `.github/workflows/ci.yml`. That job sets `SOURCE_DATE_EPOCH` from the commit, runs `tools/reproducible_build.py` (which normalizes the tarball with `tools/normalize_sdist.py`), extracts the sdist, requires every tracked file, rebuilds the wheel, and runs `pytest -q` (with `-n auto --dist=worksteal` when `pytest-xdist` is installed) in the extracted tree. Install `requirements-build.txt` into that interpreter the way CI does, ensure Node plus `npm --prefix ui/sources ci --ignore-scripts` are available for `dsh_node` and `js_typecheck`, and have Chrome or Chromium available for `ui_browser` before expecting `--full` to pass. The tool sets `UV_LINK_MODE=copy` when it is unset.

A stamp authorizes a tag for 60 minutes, and only when it records this commit, a clean tree, mode `full`, every step passed, and the same Python, ruff, and mypy versions. Neither a fast stamp nor an `--e2e` stamp authorizes a tag.

## Pull requests

On `main`, and on a manual run, CI runs the parallel `Static checks` (`lint`) job on Python 3.12 (starting immediately without waiting on `Changed paths`), the Python 3.12–3.15 test matrix (with branch coverage measured on Python 3.15 via native PEP 669 `sys.monitoring`), the macOS Python 3.15 suite, the 4-shard Windows Python 3.15 suite (`test-windows`, skipped only on docs-only PRs), `UI browser checks` (`ui-browser`), and the shipped-artifacts job. A pull request runs that same `Static checks` job, Linux matrix, 4-shard Windows suite, and artifacts job. It runs the macOS suite only when the diff touches a macOS-sensitive path: `src/essay_writer/install/mac_handoff.py`, `src/essay_writer/install/mac_keys_dialog.py`, `src/essay_writer/install/quarantine.py`, `src/essay_writer/install/camp_cite_bin.py`, `src/essay_writer/install/antigravity_plugin.py`, `src/camp_cite/styles/harvard_ctr/*`, `src/camp_cite/styles/apa7/*`, `src/camp_cite/styles/harvard_au/*`, `src/essay_writer/engine/ui_delete_archived.py`, `src/essay_writer/workspace/known_paths.py`, `src/essay_writer/workspace/vnext_projects.py`, `src/essay_writer/word/render.py`, `src/essay_writer/mcp/server_vnext.py`, `src/essay_writer/workspace/paths.py`, `src/essay_writer/workspace/durable.py`, `src/essay_writer/install/setup.py`, `src/essay_writer/server.py`, a test whose name contains mac, `first_run`, word, or path, `pyproject.toml`, `requirements*.txt`, `MANIFEST.in`, or `.github/workflows/`. Any other pull request skips the macOS job. macOS is not a required check. Seven required checks guard `main` once `Static checks` is added to GitHub branch protection: the `Static checks` job, the four Linux test jobs, and the two CodeQL analyze jobs (CodeQL comes from GitHub Default Setup rather than a checked-in workflow file). A failed path decision runs the macOS suite.

A pull request runs the shipped-artifacts job when the diff adds, deletes, renames, or copies a file, or touches `pyproject.toml`, `MANIFEST.in`, `tools/normalize_sdist.py`, `tools/reproducible_build.py`, `tools/generate_desktop_compat.py`, `tools/release_acceptance.py`, `tests/test_vnext_stdio_e2e.py`, `.github/workflows/ci.yml`, `ui/sources/src/styles.css`, `tests/snapshots/mcp_schemas.json`, `requirements-runtime.txt`, `docs/`, `contracts/*`, `src/essay_writer/FIRST-RUN.txt`, `src/essay_writer/_vendor/*`, `src/essay_writer/runtime/*`, `src/essay_writer/prompts/`, `src/camp_cite/py.typed`, `src/camp_cite/styles/*/*.json`, `src/decision_model/py.typed`, `src/decision_model/README.md`, `src/essay_ui/py.typed`, `src/essay_ui/assets/*`, or `src/essay_writer/install/dsh_plugin/assets/*`. Any other pull request skips that job. `main`, a manual run, and the release workflow still build the artifacts. A failed path decision runs the job. The decision is the same Changed paths job as the macOS filter. A pull request runs `UI browser checks` (`ui-browser`) when the diff touches `ui/sources/*`, `src/essay_ui/*`, `src/essay_writer/engine/ui_*.py`, `tests/test_ui_browser_harness.py`, or `.github/workflows/ci.yml` (and `main` or manual runs always run it).

A pull request whose every changed path is documentation takes a faster lane. Documentation is `docs/`, `README.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `ARCHITECTURE.md`, `SECURITY.md`, `HISTORY.md`, `AGENTS.md`, `CODING_STANDARDS.md`, `GLOSSARY.md`, or `THREAT-MODEL.md`. That lane still runs the parallel `Static checks` (`lint`) job on Python 3.12 plus `pytest -m contract` on `Test (Python 3.12)` instead of the full suite and the Python 3.15 coverage run (see [testing.md](testing.md) for what both cover). It skips the macOS suite, the 4-shard Windows suite, `UI browser checks`, and the shipped-artifacts job, including when the only change is under `docs/`. The four Linux jobs keep their names, so the required checks still report. A diff that also touches code, prompts, tests, or workflows does not take the lane. `main` and the release workflow do not take it either. A failed path decision runs the full suite.

Exit 1 means a step failed. Exit 2 means the environment cannot run the gate.

## Optional push hook

```bash
git config core.hooksPath .githooks
```

`.githooks/pre-push` uses `uv run --no-sync python` when `uv` is on `PATH`, and `python3` otherwise:

- Skips deleted refs and docs-only pushes.
- Runs `tools/run_gates.py --e2e --allow-dirty` on non-`main` code, UI, contract, tools, tests, or manifest pushes.
- Runs `tools/run_gates.py` on non-docs `main` pushes.
- Enforces `tools/check_release_version.py`, a fast `camp-cite-cli` pre-flight check, a fresh `--full` stamp, and `--e2e` on `refs/tags/v*` release tag pushes.

If the gate fails, the push stops and the message names the interpreter that ran it. `git push --no-verify` is the emergency path. Never use it to publish a tag.
