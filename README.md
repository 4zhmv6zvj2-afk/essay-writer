# Essay Writer
<!-- mcp-name: io.github.4zhmv6zvj2-afk/essay-writer -->

[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/4zhmv6zvj2-afk/essay-writer/badge)](https://securityscorecards.dev/viewer/?uri=github.com/4zhmv6zvj2-afk/essay-writer)
[![CI](https://github.com/4zhmv6zvj2-afk/essay-writer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/4zhmv6zvj2-afk/essay-writer/actions/workflows/ci.yml)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/16338/badge)](https://www.bestpractices.dev/projects/16338)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-Apache--2.0-blue)

Essay Writer helps university students research real journal articles, books, and reports, write in their own voice, check quotes and citations against the files on their computer, and export a formatted Microsoft Word document — all privately on their Mac, Windows 10/11, or Linux computer. It also includes **Camp Cite** for standalone reference lists.

## At a Glance

| | |
| --- | --- |
| **Platforms** | Mac, Windows 10/11, and Linux (Windows verified via automated Windows CI; hands-on desktop click-through pending). |
| **Cost & keys** | Free to use out of the box with no accounts or keys required, while optional extras unlock more search databases and Decision AI checks. |
| **Referencing** | UK Harvard (Cite Them Right, 13th ed.), Australian Harvard (UNSW), and APA 7th Edition. |
| **Languages** | English, Traditional Chinese (including Cantonese / `yue`), and Simplified Chinese (final Word essays stay in academic English). |
| **Output** | Microsoft Word files (plus optional Track Changes copies for revisions). |

## Quick Start

Pick your app for 1-click setup or paste the matching prompt into a new chat — no downloads, no Terminal, and no config files:

**Antigravity App**

```text
Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Antigravity App (follow docs/antigravity-setup.md). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or PowerShell or edit config files.
```

**DeepSeek Harness**

1. Left sidebar → **Plugins**
2. Top right → **＋ Add plugin** → **Install a third-party plugin**
3. Enter `dsh-essay-writer`, leave **Registry: Official npm registry**, click **Install**
4. On the **Installed** success screen, click **Enable now** *(required — Install alone leaves it disabled)*
5. Open the right sidebar → **Essay Writer** *(no reload or restart required)*

*Optional Discover index:* open **Plugins → Discover → Awesome DSH Plugin ▾ → Manage index sources…**, enter `https://raw.githubusercontent.com/4zhmv6zvj2-afk/essay-writer/dsh-discover/dsh-market-index.json` in **Source address**, click **＋ Add**, select the **Essay Writer** index, click **Install** on the Essay Writer card, and click **Enable now** *(not needed for the npm-name path above)*. Intel Macs (`darwin/x64`) are not supported; 32-bit Windows (`win32/ia32`) and musl Linux users should follow [docs/dsh-setup.md](docs/dsh-setup.md) Option 2.

**Grok Build (Desktop & CLI)**

```text
Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Grok Build (Desktop or CLI) on my computer by running essay-writer --attach-mcp (which configures both Desktop ~/.cursor/mcp.json and CLI ~/.grok/config.toml). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.
```

**Grok Bot**

```text
Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Grok Bot (follow src/essay_writer/FIRST-RUN.txt). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.
```

**Other compatible apps**

```text
Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer for this app on my computer using the Manual setup and updates section in README.md. Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.
```

Need manual or offline instructions? See [Manual setup and updates](#manual-setup-and-updates) below.

## See what it can do

On supported apps (Antigravity App and DeepSeek Harness), a live 4-tab view sits right beside your chat. See [docs/companion-ui.md](docs/companion-ui.md) for the full tour.

**Progress & Review** — Track each step from your brief to the independent review and final Word file.

![Progress and Review companion tab](docs/images/ui-progress-review.png)

**Citations & Sources** — See every cited paper side by side with the exact quote and page backing your draft.

![Citations and Sources companion tab](docs/images/ui-sources-citations.png)

**Writing Sheet** — Write 2–6 short notes in your own words (a key argument, angle, or bullet per section) in the side-by-side tab or Word before drafting starts.

![Writing Sheet companion tab](docs/images/ui-writing-sheet.png)

**Draft** — Read your draft section by section, inspect flagged sentences, and edit prose without breaking citations.

![Draft companion tab](docs/images/ui-draft-studio.png)

**Final Word document** — Export a submission-ready Word essay with formatted headings, in-text citations, and an alphabetical References list.

![Final Word document with formatted citations and references](docs/images/word-output-sample.png)

## Using Essay Writer (students)

Start a new chat and drop in your assignment brief. Most essays take five short steps with 3–4 quick approvals (more in [docs/workflow.md](docs/workflow.md) and [docs/academic-writing-helpers.md](docs/academic-writing-helpers.md)):

```mermaid
flowchart LR
    S1["1. Brief"] --> S2["2. Sources & plan"]
    S2 --> S3["3. Notes & draft"]
    S3 --> S4["4. Fact-check & review"]
    S4 --> S5["5. Final Word file"]
```

1. **Brief** — Confirm your question, format (essay, report, or reflective diary), word limit, and referencing style ([UK Harvard](docs/referencing-harvard.md), [Australian Harvard](docs/referencing-harvard-au.md), or [APA 7th](docs/referencing-apa.md)).
2. **Sources & plan** — Reads real open-access papers, highlights disagreements, and asks you to approve the plan. *(Pauses only if key PDFs are behind a paywall.)*
3. **Notes & draft** — Add 2–6 short writing notes in your own words (in Word or the side-by-side tab) to guide the structure and voice — or skip — then draft section by section.
4. **Fact-check & review** — Checks quotes, page numbers, and claims against the opened papers, with plain mark-scheme feedback.
5. **Final Word file** — Approve the reviewed draft to export your Word file. Finished versions stay archived; upload an edited or tutor-commented copy anytime for Version 2 with Track Changes.

The chat tells you the exact folder where your file was saved and does not invent a Documents path:

- If you chose a Mac or Windows folder during setup, copies go to `Documents/Essay Bot/<module>/<essay id>/` (or the custom folder you picked).
- Otherwise, files stay in your local essay folder.

## Optional Decision AI checks

Free built-in checks work right away. Optional **Decision AI** (decision and reranker models) adds fast probability checks that spotlight possible issues ([setup guide](docs/decision-reranker-setup.md), [how checks work](docs/verification-methodology.md), [calibration report](docs/decision-calibration-report.md)):

```mermaid
flowchart LR
    C1["Local rules (always on)"] --> C2["Decision AI triage (optional)"]
    C2 --> C3["Independent check"]
    C3 --> Out["Final result"]
```

- **Better reading list:** Filters off-topic keyword matches and flags papers with counter-evidence.
- **Early outline check:** Spots readings that contradict a point before drafting starts.
- **Text, chart & table check (beta):** Compares cited sentences against saved PDF text, charts, and tables.

## Academic integrity

- **Your responsibility:** Using a drafting tool without disclosure, or where a course forbids it, is your decision and responsibility. If your course bans generative assistance, do not use Essay Writer.
- **Built-in checkpoints:** You approve the brief and plan, add or skip your writing sheet, and approve the reviewed draft before export. It can draft a chat-only University AI-Use Declaration to paste into your course's AI-disclosure box (never added to your Word file).
- **No submission:** Coursework is always submitted by you.

## Updating

Just ask in chat to check for or install updates. Your essays, settings, and Word files stay untouched — start a new chat after updating.

---

## Manual setup and updates

Releases ship on GitHub (verifiable reproducible source/wheel archives) and on PyPI as [`essay-writer-mcp`](https://pypi.org/project/essay-writer-mcp/) (`uvx --from essay-writer-mcp essay-writer`, `uvx --from essay-writer-mcp essay-writer --reviewer`, or `pip install essay-writer-mcp`). The listing is also published to the Official MCP Registry (`io.github.4zhmv6zvj2-afk/essay-writer`).

| Host | Protocol / status | Attach method | Guide |
| --- | --- | --- | --- |
| **Antigravity App** (macOS & Windows) | Verified on macOS (`MCP 2026-07-28`); Windows verified via CI | `--attach-antigravity` | [docs/antigravity-setup.md](docs/antigravity-setup.md) |
| **DeepSeek Harness** (`dsh`) | Verified (`MCP 2026-07-28`) | `dsh-essay-writer` (npm / Discover) or `--attach-dsh` | [docs/dsh-setup.md](docs/dsh-setup.md) |
| **Grok Build** (Desktop & CLI) | Verified on macOS (`MCP 2025-11-25`) — full workflow and native approval form cards on Desktop; companion 4-tab UI renders on Antigravity App and DeepSeek Harness | `--attach-mcp` (writes project `.grok/config.toml`, plus `~/.cursor/mcp.json` when `~/.cursor` exists and `~/.grok/config.toml` when `~/.grok` or `GROK_HOME` exists) | — |
| **Grok Bot** | Verified (`MCP 2025-11-25`) | First-run setup / `--attach-mcp` | [src/essay_writer/FIRST-RUN.txt](src/essay_writer/FIRST-RUN.txt) |
| **Other local stdio MCP hosts** (macOS, Windows & Linux) | Compatible (`MCP 2025-11-25` floor + `2026-07-28`) | Manual `mcpServers` JSON | Below |

Automatic Grok Build Desktop `~/.cursor/mcp.json` configuration via `--attach-mcp` and the absolute Python `-P` launch path are included in `v0.19.2`.

Both macOS and Windows 10/11 support the private `essay-writer --set-keys` pop-up. To enable optional search or Decision AI keys via environment variables on Linux (or in headless or locked-down environments), see [docs/decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables](docs/decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables).

### Antigravity App (manual / offline)

For manual or offline release archive notes, see [docs/antigravity-setup.md](docs/antigravity-setup.md).

### DeepSeek Harness (`dsh`)

Install in one click via **Plugins → ＋ Add plugin → Install a third-party plugin** → enter `dsh-essay-writer` → **Install** → **Enable now**, or add `https://raw.githubusercontent.com/4zhmv6zvj2-afk/essay-writer/dsh-discover/dsh-market-index.json` via **Plugins → Discover → Awesome DSH Plugin ▾ → Manage index sources…**. Intel Macs (`darwin/x64`) are not supported. The 1-click launcher also does not support `win32/ia32` (and skips private Python `uv` fallback on musl Linux). Alternatively, attach a local checkout with `essay-writer --attach-dsh` (add `--dsh-profile NAME`, `--plugin-dir FOLDER`, or `--no-reviewer` as needed). Both mount `essay_writer`, `essay_reviewer`, and the 4-tab companion sidebar over stdio, write zero secrets to disk, and share `~/.essay-writer` settings and keys. See [docs/dsh-setup.md](docs/dsh-setup.md).

### Grok Bot

Setting up Grok Bot on a computer is an operator task. The full procedure is in [src/essay_writer/FIRST-RUN.txt](src/essay_writer/FIRST-RUN.txt). For the short setup path, paste this into the Grok Bot chat (where the Grok Bot chat persona is named **Essay Bot**):

```text
Download https://github.com/4zhmv6zvj2-afk/essay-writer.
Read the README and src/essay_writer/FIRST-RUN.txt.
Add Essay Bot to this Grok Bot from docs/templates/essay-bot.share.json.
Set up essay-writer.
```

First-run setup writes `.grok/essay-bot.share.json` with both `essay-writer` and `essay-reviewer` (unless `--no-reviewer` is passed), whereas `docs/templates/essay-bot.share.json` defines `essay-writer` alone.

Essay Bot prompts in chat for three choices:

1. Where Word files should be saved on your Mac (or skip for chat-only delivery).
2. Whether setup may install Grok Build (or upgrade an older `cursor-agent` install via `cursor-agent update --channel grok`), followed by signing in with `grok login` on the Grok Bot computer when prompted.
3. Optional search helpers: your Consensus key and plan tier, an email for free Unpaywall PDF lookup, and a free OpenAlex key.

Paste keys only when prompted by the secret input.

### Other standard MCP hosts (macOS, Windows & Linux)

Download and extract a verified `.tar.gz` sdist release archive (`essay_writer-<version>.tar.gz`) and run `./bootstrap.sh` on macOS/Linux (creating `.venv/bin/essay-writer`) or `powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1` on Windows (or, from a git checkout, run `uv sync --extra dev`), then point your MCP host (e.g. Claude Desktop, Claude Code, Codex CLI, Cherry Studio, Cursor, LM Studio) at the absolute binary for both the writer server and the isolated `--reviewer` server:

```json
{
  "mcpServers": {
    "essay-writer": {
      "command": "/path/to/essay-writer/.venv/bin/essay-writer",
      "args": []
    },
    "essay-reviewer": {
      "command": "/path/to/essay-writer/.venv/bin/essay-writer",
      "args": ["--reviewer"]
    }
  }
}
```

On Windows, launch through Python safe path (`-P`) to avoid locked `.exe` shims during updates and prevent current-folder shadowing:

```json
{
  "mcpServers": {
    "essay-writer": {
      "command": "C:\\Users\\student\\AppData\\Local\\EssayWriter\\install\\.venv\\Scripts\\python.exe",
      "args": ["-P", "-m", "essay_writer"]
    },
    "essay-reviewer": {
      "command": "C:\\Users\\student\\AppData\\Local\\EssayWriter\\install\\.venv\\Scripts\\python.exe",
      "args": ["-P", "-m", "essay_writer", "--reviewer"]
    }
  }
}
```

### What setup does to the computer

- **Installs hash-pinned build and runtime dependencies first, then Essay Writer.** Both `requirements-build.txt` and `requirements-runtime.txt` are required and installed with `--require-hashes` before installing the package with `--no-deps --no-build-isolation`. A hash mismatch halts the install before the package step runs. If dependencies succeed and the package install fails, setup reports that dependencies remain installed without rollback. The offline `essay-writer --install-upload` path requires both `requirements-build.txt` and `requirements-runtime.txt` inside the zip before unpacking, with no unpinned fallback.
- **Verifies upload checksums when present.** Pass `--upload-sha256` or place a sibling `essay-writer.zip.sha256` or `SHA256SUMS` file beside the zip. With no checksum, installation proceeds and reports `upload_verified: false`. If a `SHA256SUMS` file is present but lists no entry for the zip, setup treats the install as unverified rather than treating the file as absent and reports that the file omits the entry. Because the zip's build backend runs during installation, only pass archives you built or trust.
- **Downloads a private Python 3.15 if needed.** This runs only after you agree and only when no suitable Python is already available; existing system Python installs are left untouched.
- **Configures Word deliverable storage.** Saves Word files to `Documents/Essay Bot` or another folder you choose, or keeps essays in chat only.
- **Grok Bot only — installs Grok Build (`grok --version` showing `grok 2.` and `[unified]`) in two gated steps when consented and missing.** If an older `cursor-agent` install is present, setup switches it with `cursor-agent update --channel grok`. Running with `--install-grok` authorizes downloading `https://x.ai/cli/unified/install.sh` to disk, printing its SHA-256, byte count, and path, and stopping (`grok-install-needs-hash`). Executing the script requires passing that expected hash via `--grok-sha256 <hash>` or `ESSAY_WRITER_GROK_INSTALL_SHA256`; any mismatch stops with `grok-install-hash-mismatch` and executes nothing. Setup downloads nothing without consent and does not pipe remote scripts into a shell. Never install grok on the Mac. (This rule applies to Grok Bot setups only; Grok Build Desktop and CLI are separate local installs.)

Because a SHA-256 hash binds bytes rather than vendor identity, operators who want to inspect the vendor script directly can skip automated installation and run:

```bash
curl -fsS https://x.ai/cli/unified/install.sh -o grok-install.sh
shasum -a 256 grok-install.sh # Linux: sha256sum grok-install.sh
bash grok-install.sh
```

### CLI updates & proxy egress

From the command line (or on headless operator hosts):

```text
essay-writer --check-update
essay-writer --update
```

`--check-update` queries the GitHub Releases API for the newest version (falling back to the public releases feed if blocked or rate-limited). `--update` downloads the release archive, verifies its SHA-256 checksum against `SHA256SUMS` (with opt-in Sigstore verification via `--verify-signature` when `cosign` is on `PATH`; see [Verify a release](#verify-a-release)), installs the hash-pinned runtime and updated package, and runs a health check. If runtime requirements succeed and a later step fails, the updater reports that the environment changed without rolling back. Your essay workspace (`/workspace/Essay-writer` on Grok Bot, `~/Library/Application Support/EssayWriter` on Mac, or `%LOCALAPPDATA%\EssayWriter` on Windows) and saved setup stay untouched.

On hosts whose proxy resolves external domains to the standard fake-IP range, set `ESSAY_WRITER_TRUSTED_EGRESS` to a subnet of `198.18.0.0/15` in the environment or setup secrets file. Any invalid token or out-of-range subnet disables the opt-in. Proxies using other ranges such as `10.0.0.0/8` or `100.64.0.0/10` are not supported. Leave this setting empty everywhere else.

If you run from a git checkout, update with `git pull`; `--update` refuses a source checkout unless you pass `--force` to replace it with a release package.

## How it works

- **8-tool single-database MCP surface (7-tool writer server + 1 isolated reviewer server) plus Companion MCP App.** Bare `essay-writer` launches the 7-tool stateless writer server (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`) backed by one cloud-sync-safe `sequence.db` file, plus on the writer server only the 4-tab SEP-1865 (MCP Apps UI) Companion MCP App resource (`ui://essay-writer/sources.html`, `text/html;profile=mcp-app`) and 8 app-only tools (`essay_ui_sources_state`, `essay_ui_source_set_title_casing`, `essay_ui_source_set_manual_citation`, `essay_ui_writing_sheet`, `essay_ui_draft_state`, `essay_ui_draft_edit_sentence`, `essay_ui_draft_save_section`, `essay_ui_delete_archived`; `visibility: ["app"]` is a host-enforced MCP Apps hint rather than server-side authorization over the shared writer stdio connection, while server-side plan-approval, archived-lock, live `UNSUPPORTED_SECTION` manual-citation checks, title-casing enum validation, citation-marker, Gate 1 checks on `essay_ui_draft_save_section`, `expected_ir_sha256`, and native OS Move to Trash confirmation on `essay_ui_delete_archived` remain enforced). `essay-writer --reviewer` launches the separate `essay_review` server (read-only manuscript inspection with verdict-only writes; `--vnext` and `--vnext --reviewer` remain accepted CLI compatibility aliases).
- **Five-phase state machine:** Every essay progresses deterministically through `INGEST_CONTRACT` → `EVIDENCE_GRAPH` → `MICRO_SHEET_AND_DRAFTING` → `VERIFY_AND_REVISE` → `COMPILE`, producing `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, `<module>-provenance.json`, `<module>-evidence-map.html` (private local reference-to-PDF map, never copied to Documents or submitted), and (on V2+) `<module>-track-changes-v<N-1>-to-v<N>.docx`.
- **Isolated independent reviewer.** `essay-writer --reviewer` isolates `essay_review` in a separate process, opening `sequence.db` read-only (`?mode=ro` + `PRAGMA query_only = ON`) during manuscript inspection and writing only sealed verdicts and provenance events via `record_verdict`. Fresh-context independence relies on the host launching a fresh reviewer session (or pass `--no-reviewer` for separate host profiles), and final Word compilation refuses until the reviewer seals a `PASS` verdict matching the exact saved draft hash (`ir_sha256`).
- **Durable confirmations with native popups & MRTR.** Stops 1, 3, and 4, roll-forward/archived-module reopen (`.pending-rollforward/<tx_id>.json`), and whole-module delete (`.pending-module-delete/<tx_id>.json`) open native MCP `2025-11-25` Form Elicitation popups or `2026-07-28` MRTR (Multi Round-Trip Requests) `InputRequiredResult` prompts on popup-capable hosts, backed by durable `pending_tx` previews in `sequence.db` (or workspace pending records outside the module folder) with chat fallback and no time expiry via `essay_project(action="resume")`; stale previews refuse cleanly with `tx-stale`. See [docs/workflow.md](docs/workflow.md).
- **Single-file persistence & multi-language setup.** Every new essay writes solely to `sequence.db` (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, zero lingering `-wal`/`-shm` sidecars in iCloud Drive, OneDrive, or Dropbox) plus visible essay files (briefs, PDFs, `writing-sheet.docx`, compiled Word outputs). Directories without `sequence.db` are ignored by project discovery and left untouched on disk. `essay_system(action="set_language")` persists UI and popup language (`en`, `zh-HK`, `yue`, `zh-CN`) in `setup.json`. Antigravity App (`--attach-antigravity`), DeepSeek Harness (`dsh-essay-writer` or `--attach-dsh`), Grok Build (`--attach-mcp`), and any local Grok Bot install share `~/.essay-writer/setup.json` (`%USERPROFILE%\.essay-writer\setup.json` on Windows) and `~/Documents/Essay Bot` (OneDrive-aware `Documents\Essay Bot` on Windows), and essays move between these hosts via `essay_project(action="export" | "import")`.
- **Camp Cite referencing engine (`camp_cite`).** Isolated stdlib-only referencing engine supporting `harvard_ctr` (*Cite Them Right*, 13th ed.), `harvard_au` (UNSW / Australian Harvard), and `apa7` (APA 7th Edition) across 17 source types — all three exclusively executed by the pinned Lean 4 `camp-cite-cli` `v0.6.2` kernel (`v0.5.0` baseline: `9,832` kernel-checked Lean 4 theorems, standard axioms only, `0 sorry`), where Lean 4 proofs check core structural guarantees such as the sorting algorithm and ordering rules, safe JSON encoding/decoding, refusing unsupported source types, and formatting examples checked at build time, alongside dated `2026-12-30` `v0.5.0`-baseline official-guide reference checks passing 100% across all three styles (`231/231` UK Harvard, `184/184` APA 7th, `100/100` Australian Harvard, and `57/57` public synthetic cross-style bank; see [referencing-harvard.md](docs/referencing-harvard.md), [referencing-apa.md](docs/referencing-apa.md), and [referencing-harvard-au.md](docs/referencing-harvard-au.md)) — offline by default (optional opt-in Crossref/OpenAlex lookup), with citation-reference linkage, ordering, missing-year, cross-style, and strict *Cite Them Right* (13th ed.) lints, plus surgical OpenXML `.docx` conversion.
- **Optional decision & reranker models.** Built-in local ranking and deterministic checks run free out of the box; opt-in providers (via private `essay-writer --set-keys` dialogs on macOS and Windows, or env config elsewhere) enable neural discovery reranking, Stop 1 plan contradiction checks, two-lane text + visual (PDF/PNG) claim grounding, and non-blocking prompt-injection sentinels. See [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md), [docs/verification-methodology.md](docs/verification-methodology.md), and [docs/decision-calibration-report.md](docs/decision-calibration-report.md).
- **Prompt-driven and packaged locally.** Runtime instructions, Antigravity skill rules, and referencing guides live in `src/essay_writer/prompts/`, `src/essay_writer/runtime/`, and `src/camp_cite/` and ship inside the package rather than being fetched at runtime.
- **Published as source.** Students and operators can inspect everything that runs on their computer and verify that any release matches this repository.

### Citation policy

The default gather floor before drafting is 8 distinct works per 1,000 words (rounded up). When the assignment states no source count, cited sources are capped at 12 distinct works per 1,000 words. When the brief states a higher count, that stated count becomes the cap instead of adding to the 12-per-1,000 rate.

Every cited source must be opened from a real file on disk inside the essay folder. Draft prose uses strict source markers (`[@S1]`, `[@S1, p. 12]`, `@S1`, and secondary `"cited in"` / `"as cited in"` markers); raw author-year citations and model-authored reference lists are blocked deterministically, and final compilation builds the formatted Harvard (Cite Them Right, UK), Harvard (Australian / UNSW), or APA 7th Edition citations and alphabetical References list from the verified `EvidenceCatalog`.

## Development

Requires Python 3.12 or newer on macOS, Windows 10/11, or Linux:

```bash
uv sync --extra dev
uv run python tools/run_gates.py # full local fast gate (docs, snapshot, schemas, lint, mypy, compartments, file sizes, duplicates, dead code, hygiene, pin audit, pytest)
uv run pytest # the full suite
uv run ruff check src tests tools
uv run ruff format --check --force-exclude src tests tools
uv run mypy src
uv run python tools/generate_docs.py --check
uv run python tools/update_prompt_snapshot.py --check
uv run python tools/update_schema_snapshot.py --check
uv run pytest --cov=essay_writer --cov=camp_cite --cov=decision_model --cov=essay_ui --cov-report=term # CI floor 83%
```

Reference docs for contributors:

- [ARCHITECTURE.md](ARCHITECTURE.md): package layout, module map, and 5-phase flow.
- [docs/companion-ui.md](docs/companion-ui.md): 4-tab Companion MCP App UI tour, screenshots, and app-only tools.
- [docs/ui-style.md](docs/ui-style.md): `--ui-*` design tokens, layout conventions, and `ui/sources/` build commands.
- [docs/testing.md](docs/testing.md): test organization and prompt snapshot regeneration.
- [docs/gates.md](docs/gates.md): local fast gate script and CI path filters.
- [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md): optional decision & reranker model setup.
- [docs/verification-methodology.md](docs/verification-methodology.md): end-to-end deterministic, Decision AI, and isolated reviewer verification architecture.
- [docs/decision-calibration-report.md](docs/decision-calibration-report.md): 5-model-family Decision AI calibration benchmark, rare-event precision, and threshold report.
- [docs/writing-clarity-calibration-report.md](docs/writing-clarity-calibration-report.md): Writing clarity & readability calibration report (25-passage offline gate calibration, cross-discipline benchmark, and blind cross-family evaluation).
- [docs/operator-log.md](docs/operator-log.md): debug log, event stream, and internal environment overrides.
- [docs/runbook.md](docs/runbook.md): five-minute release check, student support bundle, and immutable-release hotfix.

Dependency files: `uv.lock` is the developer lockfile, `requirements-ci.txt` pins CI, `requirements-build.txt` pins build tools, and `requirements-runtime.txt` is the hash-pinned runtime set for verifiable manual installs.

## Verify a release

From 0.9.19 onward, each GitHub release ships the wheel, the source distribution (`.tar.gz`), `SHA256SUMS`, a `.sigstore.json` bundle for each of those three files, and `provenance.intoto.jsonl`. (Releases 0.9.15 through 0.9.18 shipped only the wheel, sdist, and `SHA256SUMS` without signatures or attestations.)

Download all `0.26.1` release files into one directory (`essay_writer-0.26.1-py3-none-any.whl`, `essay_writer-0.26.1.tar.gz`, `SHA256SUMS`, the three `.sigstore.json` bundles, and `provenance.intoto.jsonl`), then verify checksums, signatures, and build provenance:

```bash
# 1. Verify SHA-256 checksums
shasum -a 256 -c SHA256SUMS # macOS; Linux: sha256sum -c SHA256SUMS

# 2. Verify Sigstore signatures against the release workflow identity on main
cosign verify-blob \
  --bundle essay_writer-0.26.1-py3-none-any.whl.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  essay_writer-0.26.1-py3-none-any.whl

cosign verify-blob \
  --bundle essay_writer-0.26.1.tar.gz.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  essay_writer-0.26.1.tar.gz

cosign verify-blob \
  --bundle SHA256SUMS.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  SHA256SUMS

# 3. Verify GitHub build provenance attestations
gh attestation verify essay_writer-0.26.1-py3-none-any.whl \
  --repo 4zhmv6zvj2-afk/essay-writer \
  --signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml \
  --source-ref refs/heads/main
gh attestation verify essay_writer-0.26.1.tar.gz \
  --repo 4zhmv6zvj2-afk/essay-writer \
  --signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml \
  --source-ref refs/heads/main
```

Releases from 0.3.0 onward use a reproducible build on a pinned `ubuntu-24.04` runner with a pinned `cosign` release. The release workflow builds the wheel and sdist twice with `SOURCE_DATE_EPOCH` set to the tagged commit timestamp and hash-pinned build tools, requires byte-identical SHA-256 hashes before uploading or signing, and verifies each signature and attestation after signing. (Releases 0.9.15 through 0.9.18 predated that workflow.) A separate reproduce workflow rebuilds published releases from their tags and fails on any hash mismatch. You can reproduce a build locally:

```bash
git checkout v0.26.1
python -m pip install --require-hashes -r requirements-build.txt
SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)" \
    python tools/reproducible_build.py --outdir dist-rebuild
cd dist-rebuild && shasum -a 256 *.whl *.tar.gz # Linux: sha256sum
```

If those hashes match the release's `SHA256SUMS`, the artifacts are byte-identical to what the tag builds. `tools/reproducible_build.py` normalizes sdist metadata to `SOURCE_DATE_EPOCH` and checks two identical passes; a plain `python -m build` will not match.

The sdist includes the full test suite, fixtures, and prompt snapshot, so `pytest` runs directly from the extracted source archive. The 0.2.1 artifacts predate this setup and are not reproducible; see [HISTORY.md](HISTORY.md).

## Project status

Maintained in the open by one person primarily for bug reports; there is no public feature roadmap or community governance process (see [CONTRIBUTING.md](CONTRIBUTING.md)). Public history starts with a 0.2.1 import snapshot, and 0.3.0 is the first release built and tagged from commits in this repository; see [HISTORY.md](HISTORY.md). For the threat model and security guarantees, see [SECURITY.md](SECURITY.md#threat-model); for vulnerability reporting, see [SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE) (`Apache-2.0`) © 2026 `4zhmv6zvj2-afk`

The vendored bootstrap files (`bootstrap.sh`, `bootstrap.ps1`, and `src/essay_writer/_vendor/python_mcp_bootstrap.py`) are copied verbatim from [`python-mcp-bootstrap`](https://github.com/4zhmv6zvj2-afk/python-mcp-bootstrap) under the MIT License.
