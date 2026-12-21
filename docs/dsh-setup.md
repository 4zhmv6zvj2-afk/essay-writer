# Setting up Essay Writer in DeepSeek Harness (`dsh`)

Essay Writer ships a native **DeepSeek Harness** (`dsh`) plugin adapter alongside Antigravity App and Grok Bot (powered by the Grok Build CLI). It writes a local, self-contained 5-file bundle outside the repository (`~/.essay-writer/dsh-plugin` by default) that mounts both the writer server (`essay_writer`) and the isolated reviewer server (`essay_reviewer`) over stdio.

## User Setup

### Requirements

- macOS or Linux (POSIX `fcntl` locking is required; native Windows is not supported).
- Python 3.12+ with `essay-writer` installed in its virtual environment — if you have not installed `essay-writer` yet, follow [the Quick Start instructions in README.md](../README.md#other-standard-mcp-hosts-macos--linux) to bootstrap `.venv/bin/essay-writer`.
- DeepSeek Harness Desktop or the `dsh` CLI (optional during bundle creation — if `dsh` is missing or locked, the bundle is still written cleanly for manual import).

### Attach the plugin bundle

Run:

```bash
essay-writer --attach-dsh
```

Useful flags:

| Flag | Purpose |
| --- | --- |
| `--dsh-profile NAME` | Target a specific DeepSeek Harness profile (validated against `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`, no `..`). Defaults to `$DSH_PROFILE`, then existing non-symlink `desktop`, then `web`, then `desktop`. |
| `--plugin-dir FOLDER` | Write the 5-file plugin bundle to a custom directory instead of `~/.essay-writer/dsh-plugin` (must not be a symlink or inside the source checkout). |
| `--no-reviewer` | Mount only `essay_writer` (`mcp__essay_writer__*`) and omit `essay_reviewer`. |

#### What gets written

`--attach-dsh` atomically writes five files under the bundle directory (refusing symlinks on the directory, `locale/`, and every file):

- `package.json` — `@local/essay-writer-mcp` manifest pointing `dsh.bundle.patch` at `./cordis.patch.yml`.
- `cordis.patch.yml` — inserts `@deepseek-ai/dsh-mcp-client` stdio rows for `essay_writer` (`toolCallTimeoutMs: 300000`) and, unless `--no-reviewer` is passed, `essay_reviewer` (`toolCallTimeoutMs: 120000`), both with `failOnStartupError: true` and an absolute Python interpreter path.
- `locale/en.json` — display title and tool summary (`mcp__essay_writer__*`, plus `mcp__essay_reviewer__essay_review` when enabled).
- `icon.svg` — static local quill icon (no scripts or external URLs).
- `README.md` — DeepSeek Harness workflow and maintenance notes.

### Secrets and settings

The adapter writes **zero** secret values into the bundle. Shared settings and optional API keys continue to live in `~/.essay-writer`:

- `~/.essay-writer/setup.json` — workspace paths and preferences.
- `~/.essay-writer/setup.secrets.json` — optional API keys stored with mode `0600` (for example via `essay-writer --set-keys` on macOS).

In `cordis.patch.yml`, the `env` block uses a single `!!js` `Object.fromEntries(...)` expression that forwards only non-empty, trimmed values for `OPENALEX_API_KEY`, `CONSENSUS_API_KEY`, `GEMINI_API_KEY`, `TYPESAFE_API_KEY`, and `OPENROUTER_API_KEY`. Unset or blank variables are omitted cleanly so they never fail schema validation and never shadow `~/.essay-writer/setup.secrets.json`.

Other optional helpers are configured outside that 5-key `cordis.patch.yml` forwarding list:

- **Unpaywall (`ESSAY_WRITER_UNPAYWALL_EMAIL`):** Save your email via `essay-writer --set-keys` on macOS (or `essay_system(action="setup")`), which stores `ESSAY_WRITER_UNPAYWALL_EMAIL` in `~/.essay-writer/setup.secrets.json`, or set `ESSAY_WRITER_UNPAYWALL_EMAIL` in your shell/MCP environment.
- **Google Cloud (`GOOGLE_CLOUD_PROJECT` / ADC):** Configure via `essay-writer --set-keys --key google_cloud` on macOS alongside local Application Default Credentials (`gcloud auth application-default login` and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`), or set `GOOGLE_CLOUD_PROJECT` in your environment / `setup.secrets.json`.
- **Linux (and WSL/Linux VM):** Because `--set-keys` uses macOS dialogs, configure Decision AI and optional keys via environment variables or `setup.secrets.json` as described in [decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables](decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables).

### Manual registration and Electron lock fallback

When `dsh` is found (via `PATH`, `/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh`, or `DSH_NODE_EXECUTABLE`), `--attach-dsh` runs:

```bash
dsh plugin --profile <profile> add <bundle_dir>
```

and verifies that `<dsh_home>/profiles/<profile>/package.json` lists `@local/essay-writer-mcp` in both `dependencies` and `dsh.profile.bundles`.

- **`DSH_NODE_EXECUTABLE`:** If `dsh` is not on `PATH` and not in the default `/Applications/DeepSeek Harness.app` path, set `DSH_NODE_EXECUTABLE` to DeepSeek Harness's bundled Node binary so `--attach-dsh` can locate a sibling `cli/bin/dsh` (or `runtime/cli/bin/dsh`) and pass `DSH_NODE_EXECUTABLE` through to the CLI.

If DeepSeek Harness Desktop was already running, reload the Essay Writer plugin or restart DeepSeek Harness Desktop so the updated tools load.

If registration cannot complete automatically, the written bundle stays intact and the command reports `ok: true`, `registered: false`, and a clear `next_step`:

- **CLI not found (`cli_missing`):** Open DeepSeek Harness → **Plugins** → **Add plugin** → select `~/.essay-writer/dsh-plugin` (or your `--plugin-dir`).
- **Desktop app holds the profile lock (`profile_locked`):** Quit DeepSeek Harness Desktop to release the lock, then re-run `essay-writer --attach-dsh` (with `--dsh-profile NAME` if needed).
- **CLI error or unverified profile (`cli_failed` / `unverified`):** Inspect the scrubbed error detail or add the bundle via **Plugins** → **Add plugin**.

### Updating

Run `essay-writer --update` (or ask in chat via `essay_system(action="update")`). When the default `~/.essay-writer/dsh-plugin` bundle exists, the updater refreshes it automatically and preserves whether `essay_reviewer` is enabled. Custom `--plugin-dir` bundles are not auto-refreshed by `--update`; after upgrading, re-run `essay-writer --attach-dsh --plugin-dir <folder>` (adding `--no-reviewer` if desired). Restart DeepSeek Harness or start a new chat after updating so the new version is loaded.

You can also re-run `essay-writer --attach-dsh` at any time; the operation is idempotent.

---

## Host-Agent Workflow Notes (For DeepSeek Harness)

These notes apply to the host agent running inside DeepSeek Harness rather than manual user setup:

- Use `ask_user_question` for plain-language choices and confirmation prompts at student stops.
- DeepSeek Harness negotiates `mcp_form_elicitation: false` (no native MCP Form Elicitation popups). After host-card confirmation via `ask_user_question`, Stops 1 (`approve_plan`), 3 (`writing_sheet_skip`), and 4 (`approve_draft`) (plus unarchived roll-forward and `commit_section`) execute directly unless explicitly staged (`stage_preview=true` or `step="preview"`). When explicitly staged — and for actions that always stage a preview: version delete (`essay_project(action="delete")` with `essay_id` or `version`), whole-module delete (`essay_project(action="delete")` without `essay_id` or `version`, staging `.pending-module-delete/<tx_id>.json`), backup restore (`essay_system(action="backups", mode="restore")`), and roll-forward on a manually archived module (`reopen_module_roll_forward`, unless `reopen_archived_module=true` is passed) — the server persists a durable `pending_tx` preview in `sequence.db` (or `.pending-rollforward/<tx_id>.json` / `.pending-module-delete/<tx_id>.json` outside the module folder) and returns `mode: "chat_fallback"`, which the host finalizes with `confirm_action` or cancels with `discard_action`.
- For independent review, launch a fresh `subagent` or `workflow` with zero writer conversation history to call `mcp__essay_reviewer__essay_review`.
