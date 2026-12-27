# Runbook

## A crash during a save

A saved file is replaced as a whole. The writer puts the new bytes in a temp file in the same directory, flushes that file, sets the mode, then renames it over the previous file. A crash before the rename leaves the previous file. The published file keeps the previous mode. A new file is mode 0644, not the owner-only temp. Secret files are created at 0600 and do not use this path. A second save of the same bytes, with no earlier crash, leaves one file. A killed save can leave a hidden temp beside that file. The temp is not loaded, and the next save does not delete it, because another writer may still be using a temp of its own.

Current essay sequences persist their contract, verified sources, claim graph, versioned manuscript revisions, review verdicts, staged previews (`pending_tx`), and provenance timeline inside one cloud-sync-safe SQLite file: `sequence.db` (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, serialized behind a cross-platform lock (`fcntl` on POSIX / Win32 `LockFileEx` on Windows)). Every commit runs inside one atomic transaction and closes immediately so zero `-wal`/`-shm` sidecars linger on disk. A search writes the markdown, then `search-results.json`. The card the product loads is the JSON. A crash after the markdown and before the JSON leaves a new note and the previous card.

These writes stay outside that replace. Each one is a stream, a download, or a tree that is renamed into place:

- `debug.log` and `ml-events.jsonl` headers are append logs. `incident.jsonl` is a separate always-on metadata log for a fallback. It is not part of that opt-in stream.
- An update download is the installer body, not sequence state.
- The first-run installer extracts an archive into a new tree.
- The vendored pin file is not sequence state.
- A pack backup writes bytes inside a staging directory, then renames that directory.
- A photo note is published only after the photo file has moved.

Secret files are written atomically via `replace_secret_bytes` (`tempfile.mkstemp`, `harden_private_fd` applying `0600` via `fchmod` on POSIX or a protected NTFS ACL via `SetSecurityInfo` on Windows, `fsync`, and `atomic_replace`), never written as `0644` and narrowed later. They are not sequence state.

## A look-up that does not answer

A read has a connect timeout and a read timeout. The default is 20 seconds for both. A GET or HEAD retries a timeout, a DNS failure, a dropped connection, HTTP 429, or HTTP 500, 502, 503, 504, or 529. It tries three times. The wait doubles from a twentieth of a second and adds a small jitter from the clock. A POST, and any other write, tries once. A retry and the fallback after the last try are recorded in incident.jsonl. The student is not stopped. The message names the next step, such as trying the look-up again or using a direct link or a smaller file.

A response over the byte cap is not returned in part. A redirect stops after six hops (allowing one-way `http` → `https` upgrades and blocking `https` → `http` downgrades). A page cursor that repeats stops the gather. The page cap stops a cursor that keeps changing. None of these write a partial sequence file. The bytes already on disk stay until a later successful save.

## A sequence saved by an earlier 0.9 or 0.10 release

When inspecting older legacy fixtures (`tests/fixtures/state/`), read-only loaders fill missing known fields in memory (`state-field-filled`), preserve unknown fields (`state-unknown-field`), and never rewrite damaged files (`state-damaged`).

## Verify a release in five minutes

From the repository root, on the commit you are about to tag:

```bash
uv run python tools/check_release_version.py --tag v0.20.14
uv run essay-writer --health
uv run python tools/run_gates.py --full
uv run python tools/tag_release.py v0.20.14 --dry-run
```

The version check exits 0 when `pyproject.toml`, `uv.lock`, the newest `CHANGELOG.md` release heading, and—when present—`src/essay_writer/__init__.py`, `package.json`, `server.json`, `ui/sources/package.json`, `ui/sources/package-lock.json`, and `ui/sources/src/main.ts` agree with that tag. `## Unreleased` does not count as a release heading. `--health` prints JSON; check `version` matches the release (`build_commit` is empty in a source checkout unless supplied). `tools/run_gates.py --full` writes the 60-minute full gate stamp required by `tools/tag_release.py` (drop `--dry-run` when ready to cut the tag).

### Pre-Release Quick-Scan Check

1. Check the GitHub repository description and topics match the current product.
2. Check `README.md` *At a Glance* and `ARCHITECTURE.md` match any new capabilities.
3. Before minor or major releases, run a zero-context docs-only review (giving a fresh reader or AI only `README.md`, `docs/`, and the repo description — no `src/` code) before tagging.

Note that `tests/test_docs_truth.py` runs automatically inside `release.yml` (via `python -m pytest -q`) to catch mechanical drift.

The published bytes are checked from the GitHub release, not from this checkout. Download the wheel, the sdist, `SHA256SUMS`, each `*.sigstore.json`, and `provenance.intoto.jsonl` into one folder, then run the checksum, `cosign verify-blob`, and `gh attestation verify` commands in the README section "Verify a release". Do not publish a release whose checksum or attestation fails.

## Release acceptance

Before uploading or signing assets on the draft release, `.github/workflows/release.yml` automatically runs `tools/release_acceptance.py --assets-dir dist --tag "${TAG}"` (including `desktop-compat.json` verification and live-stdio stripped-`PATH` probes) and `ESSAY_WRITER_REQUIRE_UI_BROWSER=1 node ui/sources/browser_test.mjs`.

After the five-minute check and the README verify steps, `python tools/release_acceptance.py` remains available to independently verify published GitHub release assets outside CI. From the repository root, omitting `--tag` reads `project_tag()` from `pyproject.toml`; pass `--tag vX.Y.Z` for another published release:

```bash
python tools/release_acceptance.py
```

The harness is stdlib-only on the outer path. It downloads the wheel, the
sdist, `desktop-compat.json`, and `SHA256SUMS` for that tag, checks each named file against
`SHA256SUMS`, installs the wheel into a clean venv, installs the sdist into a
second clean venv, and in each venv runs `essay-writer --health` plus a stripped-`PATH` live-stdio probe
exercising the installed 8-tool MCP surface (7 writer tools + 1 isolated reviewer server),
`sequence.db` round-trips, deterministic Word compilation, atomic crash safety,
and privacy-scrubbed support bundle export (`support.zip`).

A pass prints `PASS:` lines for each check, then `ALL PASS`, and exits 0. Keep
the work tree with `--workdir /tmp/accept-<version>` (or `--keep`) when you need
the downloaded hashes and probe folders as evidence. To accept a local build
before the tag is published, put the wheel, the sdist, `desktop-compat.json`, and `SHA256SUMS` in one
folder and pass `--assets-dir` that folder with `--tag` matching the version
in those filenames. A product bug found here stops the release acceptance; do
not patch the product in the same change as this harness.

## A student report

Ask for these, and nothing that contains the essay:

- `support.zip`, from `essay_system(action="support_bundle")` or `essay-writer --support-bundle` (the CLI flag omits `sequence-snapshot.json`; only `essay_system(action="support_bundle")` includes it)
- the sequence id, such as `MOD1004AA-1`
- the step they were on
- the time they saw the problem
- a screenshot of the refusal

Open the zip. What `support.zip` contains, and what `essay-writer --debug-tail` prints, is in [Incident record](operator-log.md#incident-record) and [Opt-in record](operator-log.md#opt-in-record). `debug.log` and `ml-events.jsonl` are not in the zip. When the student already had debug on, `essay-writer --debug-export` is a separate zip and it is redacted. Do not turn debug on to produce that zip.

A line is enough to name the tool, the stage, the code, and the build. Match the code to `docs/refusals.md`. Match `build_commit` in `--health` to `health.json`. For current `sequence.db` essays, inspect the privacy-scrubbed `sequence-snapshot.json` included by `essay_system(action="support_bundle")` (CLI `essay-writer --support-bundle` does not include `sequence-snapshot.json`, and `files.json` is an empty `[]` compatibility placeholder now that pre-v0.16 legacy `state.json` folders are unsupported). Do not ask the student to paste the essay.

## A bad release

A published release is immutable. Do not replace its wheel, sdist, `SHA256SUMS`, signature, or provenance. Do not move or delete the tag.

Ship a new patch tag. Follow "Releases" in `CONTRIBUTING.md`. Create the draft, dispatch the Release workflow, and publish the draft only after that workflow succeeds.

On the bad release, edit the release notes so the first line says it is superseded by the new tag. Notes are not assets. Leave the old assets where they are.

The maintainer is the person who cuts the tag. There is no second on-call. The public notice is the GitHub release note plus a GitHub issue if a student already has the bad bytes.

## Rollback

A rollback is a new patch whose tree restores the last good behavior. It is not a retag and it is not an asset swap. Students who installed the bad tag keep those bytes until they check out the new tag.

`v0.9.19` stays where it was published. Later tags stay where they were published.

## A broken gather

The student is not stopped. The incident line uses a stable code such as `read-bad-json` or `page-cursor-repeat`, with severity `warn` or `info`. The spoken reply already names the next step. Ask for `support.zip` and the sequence id. Do not delete the sequence files to clear the gather.

## A corrupted state file

`state-damaged` means a legacy `state.json` is not a JSON object. For current `sequence.db` essays, restore a verified snapshot via `essay_system(action="backups", mode="list" | "restore")` and ask for `support.zip` (generated via `essay_system(action="support_bundle")`, which includes a privacy-scrubbed `sequence-snapshot.json`). Do not tell the student to delete `sequence.db` or `state.json`.

There is no `essay-writer --debug-wipe` CLI flag. To clear `incident.jsonl`, `incident.jsonl.1`, `debug.log`, `debug.log.1`, `ml-events.jsonl`, and `ml-events.jsonl.1` without touching sequence state, call the internal Python helper `essay_writer.diagnostics.debug_log.essay_debug_wipe("delete the logs")` or remove those files manually. The file list is in [Operator log](operator-log.md).

## Local diagnostics

Before writing ad-hoc inspection scripts for a live or recorded run, use the read-only tools under `tools/`:

- `tools/citation_report.py` — inspects recorded citation rendering and Harvard verification cases via `camp_cite_adapter`.

On macOS Antigravity installs, the live workspace and logs live under `~/Library/Application Support/EssayWriter/app/` (and on Windows under `%LOCALAPPDATA%\EssayWriter\app\`); native crash traces on macOS (such as `libpdfium.dylib` faults) live under `~/Library/Logs/DiagnosticReports/`.

