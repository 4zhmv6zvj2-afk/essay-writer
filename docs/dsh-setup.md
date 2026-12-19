# Setting up Essay Writer in DeepSeek Harness (`dsh`)

Essay Writer ships a native **DeepSeek Harness** (`dsh`) plugin adapter alongside Antigravity App and Grok Build. It writes a local, self-contained 5-file bundle outside the repository (`~/.essay-writer/dsh-plugin` by default) that mounts both the writer server (`essay_writer`) and the isolated reviewer server (`essay_reviewer`) over stdio.

## Requirements

- macOS or Linux (POSIX `fcntl` locking is required; native Windows is not supported).
- Python 3.12+ with `essay-writer` installed in its virtual environment.
- DeepSeek Harness Desktop or the `dsh` CLI (optional during bundle creation — if `dsh` is missing or locked, the bundle is still written cleanly for manual import).

## Attach the plugin bundle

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

### What gets written

`--attach-dsh` atomically writes five files under the bundle directory (refusing symlinks on the directory, `locale/`, and every file):

- `package.json` — `@local/essay-writer-mcp` manifest pointing `dsh.bundle.patch` at `./cordis.patch.yml`.
- `cordis.patch.yml` — inserts `@deepseek-ai/dsh-mcp-client` stdio rows for `essay_writer` (`toolCallTimeoutMs: 300000`) and, unless `--no-reviewer` is passed, `essay_reviewer` (`toolCallTimeoutMs: 120000`), both with `failOnStartupError: true` and an absolute Python interpreter path.
- `locale/en.json` — display title and tool summary (`mcp__essay_writer__*`, plus `mcp__essay_reviewer__essay_review` when enabled).
- `icon.svg` — static local quill icon (no scripts or external URLs).
- `README.md` — DeepSeek Harness workflow and maintenance notes.

## Secrets and settings

The adapter writes **zero** secret values into the bundle. Shared settings and optional API keys continue to live in `~/.essay-writer`:

- `~/.essay-writer/setup.json` — workspace paths and preferences.
- `~/.essay-writer/setup.secrets.json` — optional API keys stored with mode `0600` (for example via `essay-writer --set-keys` on macOS).

In `cordis.patch.yml`, the `env` block uses a single `!!js` `Object.fromEntries(...)` expression that forwards only non-empty, trimmed values for `OPENALEX_API_KEY`, `CONSENSUS_API_KEY`, `GEMINI_API_KEY`, `TYPESAFE_API_KEY`, and `OPENROUTER_API_KEY`. Unset or blank variables are omitted cleanly so they never fail schema validation and never shadow `~/.essay-writer/setup.secrets.json`.

## Manual registration and Electron lock fallback

When `dsh` is found (via `PATH`, `/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh`, or `DSH_NODE_EXECUTABLE`), `--attach-dsh` runs:

```bash
dsh plugin --profile <profile> add <bundle_dir>
```

and verifies that `<dsh_home>/profiles/<profile>/package.json` lists `@local/essay-writer-mcp` in both `dependencies` and `dsh.profile.bundles`.

If DeepSeek Harness Desktop was already running, reload the Essay Writer plugin or restart DeepSeek Harness Desktop so the updated tools load.

If registration cannot complete automatically, the written bundle stays intact and the command reports `ok: true`, `registered: false`, and a clear `next_step`:

- **CLI not found (`cli_missing`):** Open DeepSeek Harness → **Plugins** → **Add plugin** → select `~/.essay-writer/dsh-plugin` (or your `--plugin-dir`).
- **Desktop app holds the profile lock (`profile_locked`):** Quit DeepSeek Harness Desktop to release the lock, then re-run `essay-writer --attach-dsh` (with `--dsh-profile NAME` if needed).
- **CLI error or unverified profile (`cli_failed` / `unverified`):** Inspect the scrubbed error detail or add the bundle via **Plugins** → **Add plugin**.

## DeepSeek Harness workflow notes

- Use `ask_user_question` for plain-language choices at student stops.
- DeepSeek Harness negotiates `mcp_form_elicitation: false`, so Stops 1, 3, and 4 (and other confirm-gated actions) use the durable chat confirmation fallback (`confirm_action` / `discard_action`) backed by `pending_tx` previews in `sequence.db`.
- For independent review, launch a fresh `subagent` or `workflow` with zero writer conversation history to call `mcp__essay_reviewer__essay_review`.

## Updating

Run `essay-writer --update` (or ask in chat via `essay_system(action="update")`). When `~/.essay-writer/dsh-plugin` exists, the updater refreshes the bundle automatically and preserves whether `essay_reviewer` is enabled. Restart DeepSeek Harness or start a new chat after updating so the new version is loaded.

You can also re-run `essay-writer --attach-dsh` at any time; the operation is idempotent.
