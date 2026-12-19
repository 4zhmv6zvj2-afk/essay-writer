---
name: verify-essay-writer
description: >-
  Drive Essay Writer the way a student does, through the shared 8-tool MCP
  surface (7 writer tools: `essay_project`, `essay_intake`, `essay_research`,
  `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`,
  plus `essay_review` on `--reviewer`). Use
  when proving research gathering, drafting and independent review, or final
  Word compilation.
---

# Verify Essay Writer

Drive the student path on the writer tools. The Build shell mounts the 7 writer tools from `essay_writer.mcp.server_vnext` (`WRITER_TOOL_SPECS`). The command it runs is `essay-writer` with no arguments, from `placeholders/mcp.config.json`. This harness starts that same server with `python -m essay_writer`.

Keep one run on its own student folder. Set `ESSAY_WRITER_ROOT` to that folder. It must sit outside this checkout. On a machine where `/workspace` is the checkout, omitting `app_path` and `kb1_path` would write into the checkout. Always name both paths, and keep them outside the checkout.

Do not print `CONSENSUS_API_KEY`, `OPENALEX_API_KEY`, `ESSAY_WRITER_UNPAYWALL_EMAIL`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, or `TYPESAFE_API_KEY`. The helper forwards `CONSENSUS_API_KEY`, `OPENALEX_API_KEY`, `ESSAY_WRITER_UNPAYWALL_EMAIL`, `GEMINI_API_KEY`, and `OPENROUTER_API_KEY` into the server process when they are already set (it does not currently forward `TYPESAFE_API_KEY`, so optional TypeSafe reranking stays off in the helper). It never puts keys on a tool argument.

The script reads the installed package version. Doctor fails when `essay_system(action="health")` reports a different version.

## Launch

From an empty student folder, launch creates the tool tree and stops the server it started.

```bash
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer launch
```

What that does:

1. Creates `/tmp/essay-verify-student/student` and `/tmp/essay-verify-student/KB1` when `ESSAY_WRITER_ROOT` and `ESSAY_WRITER_VERIFY_KB1` are unset. Both stay outside the checkout.
2. Installs the hash-pinned packages in `requirements-runtime.txt` with `pip install --require-hashes` under `/tmp/essay-verify-student/deps` when `essay_writer` or `mcp` cannot be imported. The checkout is imported from `src` on `PYTHONPATH`.
3. Starts `python -m essay_writer` on stdio with `ESSAY_WRITER_ROOT` set to the student folder.
4. Calls `essay_system(action="setup")` with `step` `preview`, then `save`. `app_path` is the student folder. `kb1_path` is the KB1 folder. `acknowledge_skipped_searches` is true so a missing stored email or key does not block the folders. Values already in the environment are not sent as arguments.
5. Checks that `Essay-writer/`, `uploads/`, and `loose/` exist, calls `essay_system(action="health")`, and lists the mounted tools via `list_tools()`. Ready means `alive` is true, `version` is the installed package version, and `app_path` is the student folder.

Override the folders with `ESSAY_WRITER_ROOT`, `ESSAY_WRITER_VERIFY_KB1`, `ESSAY_WRITER_VERIFY_DEPS`, and `ESSAY_WRITER_VERIFY_RUN`. Pass `--run-dir` when the run directory is not under `/tmp/essay-verify-*`. Evidence defaults to `/tmp/essay-verify-evidence` (`ESSAY_WRITER_EVIDENCE`).

## Doctor

Run this before a drive, and again whenever a tool looks wrong.

```bash
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer check-setup
```

Doctor starts a new server on the same `ESSAY_WRITER_ROOT`, calls `essay_system(action="health")`, and inspects the mounted tool list with `list_tools()`. It passes only when all of these hold.

- `ok` and `alive` are true.
- `version` is the installed package version.
- `app_path` is this run's student folder.
- The mounted tools include all 7 writer tools: `essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`, and never `essay_review` on the writer server.
- Consensus, OpenAlex, and Unpaywall are reported as present or absent. The values are not included.

`essay-writer --health` is the same health check function. Doctor uses the MCP tool so the check is the one a student host calls.

## Drive

The helper script handles launch, health verification, public-wording scans, and cleanup. To verify feature workflows, read `features/README.md`, then the matching feature file, and drive the live vNext MCP tools directly against the launched student folder:

- Writer server (`python -m essay_writer`): `essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and `camp_cite`.
- Reviewer server (`python -m essay_writer --reviewer`): `essay_review` only.

For end-to-end automated coverage across the full `sequence.db` workflow, run the pytest vNext suite and `tools/release_acceptance.py`.

## Evidence

The helper writes proof under `/tmp/essay-verify-evidence/`.

- `launch.json` records the student folder, the version, and the mounted tool names.
- `doctor.json` records the health check and live `list_tools()` verification.
- `run-state.json` records the folders cleanup will remove.
- `cleanup.txt` lists the evidence names that were still there after cleanup.
- `deny-list.txt` is the public-wording scan result when you run `scan-public`.

The files do not record keys or email addresses.

## Cleanup

```bash
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer cleanup
```

Cleanup reads `run-state.json`. It sends TERM to the server process id stored at launch when that process command still contains `essay_writer`. It does not read `/proc`. It deletes the run directory only when that directory carries the marker written at launch, and only when the directory is `/tmp/essay-verify-*` or the directory passed again with `--run-dir`. A shared parent, a directory this script did not create, and a missing marker stay in place. It does not delete `/tmp/essay-verify-evidence/`.

Run cleanup after a failed drive as well, so a broken attempt does not leave a server or a student folder behind. Start the next launch from an empty student folder.

## Helpers

The helper is `.cursor/skills/verify-essay-writer/scripts/verify-essay-writer`. It is executable and exposes four subcommands:

```bash
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer launch
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer check-setup
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer cleanup
.cursor/skills/verify-essay-writer/scripts/verify-essay-writer scan-public .cursor/skills/verify-essay-writer
```

`scan-public` hashes the same deny-list entries the tests already store and reports `NO HITS` or the opaque id of a hit. It does not print the phrase.

Feature recipes live in `features/` (the legacy filenames `features/first-draft-word.md` and `features/stage-10-word.md` are retained for sdist compatibility). When the product tools change, update the feature file that names the tool, then run that feature once and keep the evidence.
