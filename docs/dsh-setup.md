# Setting up Essay Writer in DeepSeek Harness (`dsh`)

Essay Writer ships a native **DeepSeek Harness** (`dsh`) plugin alongside Antigravity App and Grok Bot (powered by the Grok Build CLI). You can install it in one click from npm / DSH Discover (`dsh-essay-writer`) or attach a local installation (`essay-writer --attach-dsh`). Both mount the writer server (`essay_writer`), the isolated reviewer server (`essay_reviewer`), and the right-sidebar 4-tab companion UI (`essay-writer-ui`).

## User Setup

### Option 1: 1-Click Install (`dsh-essay-writer` via npm or Discover)

Install the published npm package `dsh-essay-writer` directly inside DeepSeek Harness — no separate `git clone` or manual virtual-environment setup required on supported Desktop platforms.

- **From DeepSeek Harness Desktop (Official npm registry):**
  1. Left sidebar → **Plugins**
  2. Top right → **＋ Add plugin** → **Install a third-party plugin**
  3. Enter `dsh-essay-writer`, leave **Registry: Official npm registry**, click **Install**
  4. On the **Installed** success screen, click **Enable now** *(required — Install alone leaves it disabled)*
  5. Open the right sidebar → **Essay Writer** *(no reload or restart required)*

  *(From the `dsh` CLI, you can also run `dsh plugin add dsh-essay-writer`.)*
- **From DeepSeek Harness Discover (optional):** Open **Plugins → Discover → Awesome DSH Plugin ▾ → Manage index sources…**, enter the direct Format 1 index URL in **Source address**, click **＋ Add**, select the **Essay Writer** index, click **Install** on the Essay Writer card, and click **Enable now**:

  ```text
  https://raw.githubusercontent.com/4zhmv6zvj2-afk/essay-writer/dsh-discover/dsh-market-index.json
  ```

#### Platform support

- **Apple Silicon macOS (`darwin/arm64`) & 64-bit Windows (`win32/x64`, `win32/arm64`) on DeepSeek Harness Desktop:** Automatically discovers a compatible Python 3.12+ interpreter (skipping macOS binaries locked by Hardened Runtime library validation via `codesign`, as well as incompatible-architecture/Rosetta, 32-bit, and free-threaded builds), checking previously provisioned private runtimes under `~/.essay-writer/dsh-runtime/python/`, DeepSeek Harness's bundled runtime, and standard macOS locations (Homebrew, `/usr/local/bin`, Python.org framework, `~/.local/bin`, `~/.local/share/uv/python/`). If no compatible Python 3.12+ is found—including on a brand-new Mac with zero Python installed—or if a discovered system Python fails during install, the launcher automatically falls back once to hash-pinned `uv` `0.13.7` to provision a private Python 3.12 under `~/.essay-writer/dsh-runtime/python/` (set `ESSAY_WRITER_DSH_NO_UV_DOWNLOAD=1` to opt out).
- **Linux (`linux/x64`, `linux/arm64`):** Uses a system Python 3.12+ interpreter with `venv` support (rejecting incompatible-architecture and free-threaded builds), or on glibc Linux automatically provisions a private Python 3.12 via hash-pinned `uv` `0.13.7` when none is found or a system Python fails during install (musl Linux requires a pre-installed Python 3.12+).
- **Intel Macs (`darwin/x64`):** Not supported. Use Apple Silicon (`darwin/arm64`) or 64-bit Windows/Linux.
- **32-bit Windows (`win32/ia32`):** Unsupported by the prebuilt binary wheel lock (`cryptography` in `requirements-runtime.txt`). Use **Option 2: Local Attach** below instead.

#### First-run behavior

- The `dsh-essay-writer` npm package ships with **zero npm dependencies** and **zero `postinstall` scripts** (no code runs during `npm install`).
- On first launch, `lib/launcher.mjs` validates `runtime-manifest.json`, locates (or provisions via hash-pinned `uv` `0.13.7`, including a single bounded fallback if a system Python fails during install) a compatible Python 3.12+ runtime, downloads the pinned release `.whl` from GitHub, verifies its SHA-256 digest against `runtime-manifest.json`, creates a version-isolated virtual environment under `~/.essay-writer/dsh-runtime/v<version>/`, installs hash-pinned binary dependencies (`--require-hashes --only-binary=:all:`), verifies native-extension and server imports (`cryptography`, `lxml`, `pydantic_core`, `pypdfium2`, `rpds`, `essay_writer`, `essay_writer.mcp.server_vnext`) before committing `.ready`, and hands stdio directly to the Python MCP servers (`essay_writer` and `essay_reviewer`).
- On subsequent launches, hardened `checkVenvReady()` checks verify `pyvenv.cfg` and the `essay-writer` / `essay-writer.exe` console script and self-heal damaged environments; the launcher also cleans up orphaned `.staging-*`/`.uv-staging-*` directories and retains the 2 most recent unpinned previous runtime versions alongside any `.pinned` baselines.
- The Discover Format 1 index (`dsh-market-index.json`) encodes `plugins[0].repository` as `{"url": "https://github.com/4zhmv6zvj2-afk/essay-writer"}`.

#### Updating (`dsh-essay-writer`)

Update `dsh-essay-writer` through DeepSeek Harness **Plugins** (or `dsh plugin update dsh-essay-writer`), then reload the plugin or restart DeepSeek Harness. Running `essay-writer --update` or `essay_system(action="update")` inside the plugin-managed runtime under `~/.essay-writer/dsh-runtime/` is intentionally refused so the managed runtime is never mutated out of sync with the npm package.

### Option 2: Local Attach (`essay-writer --attach-dsh`)

If you already installed `essay-writer` locally (or are running from a source checkout), `essay-writer --attach-dsh` writes a local, self-contained 8-file bundle outside the repository (`~/.essay-writer/dsh-plugin` by default).

#### Requirements

- macOS, Linux, or Windows 10/11 (Windows verified on automated Windows CI; hands-on desktop click-through pending).
- Python 3.12+ with `essay-writer` installed in its virtual environment — if you have not installed `essay-writer` yet, follow [the Quick Start instructions in README.md](../README.md#other-standard-mcp-hosts-macos-windows--linux) to bootstrap `.venv/bin/essay-writer` (or `.venv\Scripts\python.exe -P -m essay_writer` on Windows).
- DeepSeek Harness Desktop or the `dsh` CLI (optional during bundle creation — if `dsh` is missing or locked, the bundle is still written cleanly for manual import).

#### Attach the plugin bundle

Run:

```bash
essay-writer --attach-dsh
```

Useful flags:

| Flag | Purpose |
| --- | --- |
| `--dsh-profile NAME` | Target a specific DeepSeek Harness profile (validated against `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$`, no `..`). Defaults to `$DSH_PROFILE`, then existing non-symlink `desktop`, then `web`, then `desktop`. |
| `--plugin-dir FOLDER` | Write the 8-file plugin bundle to a custom directory instead of `~/.essay-writer/dsh-plugin` (must not be a symlink or inside the source checkout). |
| `--no-reviewer` | Mount only `essay_writer` (`mcp__essay_writer__*`) and omit `essay_reviewer`. |

#### What gets written

`--attach-dsh` atomically writes eight UTF-8 files under the bundle directory in leaf-first order (refusing symlinks on the target directory, ancestors, subdirectories `lib/`, `assets/`, `locale/`, and every written file):

- `lib/index.js` — Cordis host bridge (`essay-writer-ui`) registering authenticated `POST /api/essay-writer/ui-html`, `POST /api/essay-writer/tools/call`, and `POST /api/essay-writer/open-file` routes.
- `lib/client.js` — right-sidebar client plugin registering the **Essay Writer** tab and running the SEP-1865 JSON-RPC 2.0 bridge inside a sandboxed `srcdoc` iframe (`sandbox="allow-scripts"`).
- `assets/sources.html` — self-contained single-file 4-tab companion UI bundle copied directly from packaged `essay_ui` (`load_sources_html(env={})`, zero external fonts or CDNs).
- `locale/en.json` — display title and plain-language plugin description (`DSH_PLUGIN_DESCRIPTION`).
- `icon.svg` — static local quill icon (no scripts or external URLs).
- `README.md` — DeepSeek Harness workflow and maintenance notes.
- `cordis.patch.yml` — inserts `@deepseek-ai/dsh-mcp-client` stdio rows for `essay_writer` (`toolCallTimeoutMs: 300000`) and, unless `--no-reviewer` is passed, `essay_reviewer` (`toolCallTimeoutMs: 120000`) with `failOnStartupError: true` and an absolute Python interpreter path, plus the `essay-writer-ui` sidebar bridge plugin row.
- `package.json` — `@local/essay-writer-mcp` manifest pointing `dsh.bundle.patch` at `./cordis.patch.yml` and exposing `./lib/index.js` and `./lib/client.js`.

### Right-sidebar companion UI & Desktop file opening

Opening the **Essay Writer** tab in DeepSeek Harness's right sidebar shows the full 4-tab companion UI:

- **Progress & Review** — workflow tracker, independent review findings, Decision AI second-check scorecard, and compiled Word deliverables.
- **Citations & Sources** — verified source cards, formatted references, citation status filters, and PDF verification badges.
- **Writing Sheet** — length-scaled planning notes with autosave/save and skip handoff back to chat.
- **Draft** — section-by-section draft view with flagged-sentence filtering, inline citation-locked sentence editing, citation-aware full-section free editing (`essay_ui_draft_save_section`), and "Ask in chat" handoff.
- **Archived-essay Move to Trash** — human-only Move to Trash / Recycle Bin for archived essays (`essay_ui_delete_archived`), gated by a native OS confirmation dialog.

On **DeepSeek Harness Desktop**, clicking **Open PDF** (in **Citations & Sources**) or **Open Word File** (in **Progress & Review**) routes through the authenticated `POST /api/essay-writer/open-file` host endpoint to DSH's `desktopFiles` service. Only local `.pdf` and `.docx` `file://` URIs minted by `essay_ui_sources_state` during the session are accepted (symlinks, non-regular files, other extensions, and remote/UNC paths are refused).

On **web or headless DeepSeek Harness profiles** where `desktopFiles` is unavailable (or `canOpen()` returns `false`), the host returns HTTP `501` and the sidebar bridge maps that to JSON-RPC `-32601`, so the UI calmly hides the Open PDF / Open Word buttons and displays its unsupported notice without errors.

### Secrets and settings

The adapter writes **zero** secret values into the bundle. Shared settings and optional API keys continue to live in `~/.essay-writer`:

- `~/.essay-writer/setup.json` — workspace paths and preferences.
- `~/.essay-writer/setup.secrets.json` — optional API keys stored with mode `0600` on POSIX or a protected NTFS ACL on Windows (for example via `essay-writer --set-keys` on macOS or Windows).

In `cordis.patch.yml`, the `env` block uses a single `!!js` `Object.fromEntries(...)` expression that forwards only non-empty, trimmed values for `OPENALEX_API_KEY`, `CONSENSUS_API_KEY`, `GEMINI_API_KEY`, `TYPESAFE_API_KEY`, and `OPENROUTER_API_KEY`. Unset or blank variables are omitted cleanly so they never fail schema validation and never shadow `~/.essay-writer/setup.secrets.json`.

Other optional helpers are configured outside that 5-key `cordis.patch.yml` forwarding list:

- **Unpaywall (`ESSAY_WRITER_UNPAYWALL_EMAIL`):** Save your email via `essay-writer --set-keys` on macOS or Windows (or `essay_system(action="setup")`), which stores `ESSAY_WRITER_UNPAYWALL_EMAIL` in `~/.essay-writer/setup.secrets.json`, or set `ESSAY_WRITER_UNPAYWALL_EMAIL` in your shell/MCP environment.
- **Google Cloud (`GOOGLE_CLOUD_PROJECT` / ADC):** Configure via `essay-writer --set-keys --key google_cloud` on macOS or Windows alongside local Application Default Credentials (`gcloud auth application-default login` and `gcloud auth application-default set-quota-project YOUR_PROJECT_ID`), or set `GOOGLE_CLOUD_PROJECT` in your environment / `setup.secrets.json`.
- **Linux (and headless or locked-down Windows environments):** On both macOS and Windows 10/11, `--set-keys` opens a native private pop-up (macOS dialog / Windows WinForms dialog). On Linux — or in headless/locked-down Windows environments (such as SSH or PowerShell Constrained Language Mode) — configure Decision AI and optional keys via environment variables or `setup.secrets.json` as described in [decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables](decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables).

### Manual registration and Electron lock fallback

When `dsh` is found (via `PATH`, `/Applications/DeepSeek Harness.app/Contents/Resources/runtime/cli/bin/dsh`, Windows `%LOCALAPPDATA%\Programs\DeepSeek Harness\resources\runtime\cli\bin\dsh.exe`, or `DSH_NODE_EXECUTABLE`), `--attach-dsh` runs:

```bash
dsh plugin --profile <profile> add <bundle_dir>
```

and verifies that `<dsh_home>/profiles/<profile>/package.json` lists `@local/essay-writer-mcp` in both `dependencies` and `dsh.profile.bundles`.

- **`DSH_NODE_EXECUTABLE`:** If `dsh` is not on `PATH` and not in the default app path, set `DSH_NODE_EXECUTABLE` to DeepSeek Harness's bundled Node binary so `--attach-dsh` can locate a sibling `cli/bin/dsh` (or `runtime/cli/bin/dsh`) and pass `DSH_NODE_EXECUTABLE` through to the CLI.
- **Windows CLI hardening:** On Windows, CLI discovery prefers `dsh.exe` over `dsh.cmd`/`dsh.bat` (rejecting `.ps1`), stops upward walks at system/temp/profile roots, resolves sibling `node.exe` + JS entrypoints without following symlinks when invoking `.cmd` shims, and rejects unsafe batch metacharacters on `cmd.exe /d /s /c` fallback.

If DeepSeek Harness Desktop was already running, reload the Essay Writer plugin or restart DeepSeek Harness Desktop so the updated tools and sidebar UI load.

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
