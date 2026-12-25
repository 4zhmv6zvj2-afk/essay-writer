# Operator log

## Opt-in record

Operators and shells use these files. End users do not. Essay Bot, Grok Bot, and Grok Build read them when they diagnose a run. Students do not use them. They are not shown in chat and they are not written into Word.

Student installs leave it off. A shell turns it on by setting `ESSAY_WRITER_DEBUG=1` on the `essay-writer` process (`true`, `on`, and `yes` do the same). `ESSAY_WRITER_DEBUG=0` keeps it off (`false`, `off`, and `no` do the same) and wins over the operator default. When that variable is unset, `"debug": true` in the setup record the server already reads also turns it on. Setup `where` `grokbot-cloud-computer` does not turn it on by itself. An operator end-to-end test flag in the setup record turns it on when that record marks operator e2e on. A student save (`where` `user-local`, or no setup record) stays off. `essay_system(action="setup")` does not ask for this and does not repeat it. A later setup leaves an existing `debug` flag in place.

One module writes one record per call. The record is one JSON object in `ml-events.jsonl`. `debug.log` is the rendered line of that same record. `essay-writer --debug-tail` prints those rendered lines. It does not turn debug on, does not create a file, and does not write an incident. `--debug-tail SEQUENCE` reads that sequence when `SEQUENCE` is an essay id or a sequence id. Any other argument reads the app-folder log. A missing live `ml-events.jsonl` prints nothing and exits 0, including when `ml-events.jsonl.1` is present. The rotated file is read only while the live file exists.

The app folder is `ESSAY_WRITER_ROOT` when it is set, otherwise the app folder stored at setup, otherwise the folder that contains this package. When `ESSAY_WRITER_ROOT` is set, the setup record is not consulted, so use `ESSAY_WRITER_DEBUG`. A sequence id writes under that sequence's work folder. The log is not given its own separate path.

A record has the UTC time and the tool. It may also have the phase (`preview`, `save`, or `read`), the sequence id, the stage, and the other set fields. `query`, `title`, `reason`, and `stderr` are stored only on this opt-in record, and only when the call supplied them. They are clipped and scrubbed before they are stored. The record has no path field. A checksum may be stored.

The first line of a new sequence file is a land record (`essay-writer.land`, the land sha, and the sequence id). That line is its own record.

At 256 KB or 200 lines, whichever comes first, on either live file, both `debug.log` and `ml-events.jsonl` are renamed to `debug.log.1` and `ml-events.jsonl.1` before the next append. These live and rotated files are created with mode `0600` (via `diagnostics/log_io.py`, guarded by a cross-process lock; protected NTFS ACL on Windows). If a rename fails, that append is skipped.

When an operator needs to delete the logs or clear the debug log, the internal Python helper `essay_debug_wipe` (`essay_writer.diagnostics.debug_log.essay_debug_wipe("delete the logs")`) clears the live files, the rotated files, and the incident record together. There is no CLI flag, settings toggle, or chat button. `essay_debug_wipe` writes nothing of its own.

`essay-writer --debug-export` packs the opt-in files that are already on disk, including the rotated names, into `debug.zip`. The export redacts home paths, volume paths, and secrets. Do not turn debug on to produce that zip.

## Incident record

This file is always on. A student install writes it when the debug log is off. The file is `incident.jsonl` in the app folder, mode 0600 on POSIX or protected NTFS ACL on Windows. The rotated copy is `incident.jsonl.1`, also mode 0600 on POSIX or protected NTFS ACL on Windows. At 256 KB or 200 lines, whichever comes first, the live file is renamed to `incident.jsonl.1` and a new file starts. An in-process lock plus a cross-process lock (`fcntl` on POSIX / Win32 `LockFileEx` on Windows) on `.incident.jsonl.lock` (mode 0600 on POSIX, protected NTFS ACL on Windows) cover that rename, append, and wipe together so concurrent callers or processes cannot rotate the same file twice or drop a line.

The app folder is `ESSAY_WRITER_ROOT` when it is set, otherwise the folder stored at setup. When neither is set, the folder that contains this package is used. That package-directory fallback is a dev-only degradation. A student install has a setup app folder or `ESSAY_WRITER_ROOT`. In this checkout, `incident.jsonl`, `incident.jsonl.1`, and `support.zip` are gitignored.

Each line is one JSON object. It has the UTC time, the build commit, a prompt hash, the sequence id, the tool, the stage, a stable code, a disposition (`retry`, `fallback`, or `refuse`), and a severity (`error`, `warn`, or `info`). An exception line adds the exception class and the code `unhandled`. The message is empty (only a legacy static allowlisted sentinel is retained internally; free-form exception messages are dropped). The line does not contain essay text, a prompt, chat, a file body, a path, or a secret value. It does not store `query`, `title`, `reason`, or `stderr`. Those four fields stay on the opt-in record. Incident lines are not copied into `debug.log` or `ml-events.jsonl`.

Historical pre-v0.12 note: `guidance-only` (severity `error`, disposition `refuse` — checklist-only look, expected friction rather than a fault) and `crash-recovered` (severity `warn`, disposition `fallback` — legacy `state.json` / `tracking/stage.json` save-log replay when `..stage.commit.*.tmp` or `.stage.commit.*.tmp` was left behind) are retired legacy-format incident codes. Current essays persist state atomically inside `sequence.db`.

`essay_system(action="support_bundle")` and `essay-writer --support-bundle` write `support.zip` in the app folder (mode 0600). Both pack the incident lines, `health.json` (version, build commit, prompt hash, and tool names), `files.json` (empty `[]` compatibility placeholder now that pre-v0.16 legacy `state.json` folders are unsupported), and `manifest.json` (counts, including soft incidents by code); `essay_system(action="support_bundle")` also includes a privacy-scrubbed `sequence-snapshot.json` for the active `sequence.db` essay. `debug.log`, `debug.log.1`, `ml-events.jsonl`, and `ml-events.jsonl.1` are not members. A logging failure does not stop the student.

## Environment overrides (operators and tests)

Set these on the `essay-writer` process, not in chat. The overrides below change behaviour; the last two are internal signals: do not set them by hand.

- `ESSAY_WRITER_MAC_HOME`. The friend's Mac home this computer can see, when a non-Darwin shell already has it mounted. On Windows without a cloud workspace, leaving it unset uses the local Windows home; on Linux, leaving it unset auto-discovers a single mounted `/Users/<name>` if present. Setting it to empty (`""`), `open`, or a non-existent folder explicitly disables the handoff (chat-only).
- `ESSAY_WRITER_RESOLVERS`. Paper look-up mode is `live` (default), `off` (skip look-ups), or `fixture` (the test set).
- `ESSAY_WRITER_UPDATE_LOCK`. The path of the process-wide `--update` lock. Unset uses `~/.essay-writer/update.lock`.
- `ESSAY_WRITER_UI_LANGUAGE`. Optional override for the student interface and popup language (`en`, `zh-HK`, `yue`, or `zh-CN`), taking precedence over `ui_language` in `setup.json`.
- `ESSAY_WRITER_UI_SOURCES_HTML`. Dev-time override pointing `essay_ui.load_sources_html` at an absolute, non-symlink `.html`/`.htm` file (owned by the current user and within `MAX_UI_HTML_BYTES`) instead of the packaged `assets/sources.html` bundle.
- `ESSAY_WRITER_IGNORE_SETUP_SECRETS`. When set to `1`, disables fallback reads from `setup.secrets.json` (used by embedded hosts and isolated tests; redaction scans remain unaffected).
- `ESSAY_WRITER_TRUSTED_EGRESS`. Opt-in fake-IP DNS subnet strictly within `198.18.0.0/15` for hosts behind a trusted proxy.
- `ESSAY_WRITER_DSH_NO_UV_DOWNLOAD`. When set to `1`/`true`/`yes`, disables automatic hash-pinned `uv` download in the DeepSeek Harness npm launcher.
- `ESSAY_WRITER_DECISION_FREE_ONLY`. When set to `1`, forces free-only OpenRouter decision models even on funded accounts (see `docs/decision-reranker-setup.md` for other Decision AI env vars).
- `ESSAY_WRITER_INTERPRETER`. Internal handoff signal. The bootstrap sets it to the interpreter it re-execs into, and a consumer reads it to skip a second bootstrap.
- `ESSAY_WRITER_BUILD`. Internal build label. It overrides the `BUILD-COMMIT` marker for one run. `essay_system(action="health")` reports it as `build_commit`.
