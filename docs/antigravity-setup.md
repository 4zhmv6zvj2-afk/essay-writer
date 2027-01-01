# Setting Up Essay Writer in Antigravity App (Mac & Windows)

This guide helps a student on a Mac or Windows 10/11 PC use Essay Writer inside Antigravity App without opening Terminal or PowerShell, editing JSON or `.env` files, or configuring MCP by hand. It shares `~/.essay-writer/setup.json` (`%USERPROFILE%\.essay-writer\setup.json` on Windows) and `~/Documents/Essay Bot` (OneDrive-aware `Documents\Essay Bot` on Windows) across Antigravity App, DeepSeek Harness (`dsh`), and any local Grok Bot install, so essays and Word files stay compatible across all three apps. (Windows support is verified via automated Windows CI; hands-on desktop click-through is pending.)

## Student Quick Start

You do not need to visit GitHub Releases, pick release assets, download a `.tar.gz` file, or open Terminal. Open **Antigravity App** on your Mac or Windows PC, start a new chat, and paste this prompt:

> Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Antigravity App (follow `docs/antigravity-setup.md`). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or PowerShell or edit config files.

You can write in any language, and Antigravity will reply in the language you use.

### Offline or Manual Archive Fallback

If you already downloaded `essay_writer-<version>.tar.gz` (or a release zip) from GitHub Releases or received it offline, open **Antigravity App**, attach or mention the archive, and paste this prompt:

> Please set up Essay Writer from the attached release archive in Antigravity App. Ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or PowerShell or edit config files.

## Operator Instructions (For Antigravity)

Run these steps quietly in the background. Keep every student-facing message in plain language matching the student's language, with no raw CLI flags, internal tool names, or config paths unless the student asks.

### 1. Fetch and Verify the Latest Release (Zero-GitHub Path)

When the student did not attach an archive, fetch the latest release quietly in the background (if the student already attached `essay_writer-<version>.tar.gz` or a release zip, skip straight to step 2):

1. Query `https://api.github.com/repos/4zhmv6zvj2-afk/essay-writer/releases/latest` to find the latest release tag and asset URLs. If the API is blocked or rate-limited, fall back to the public releases feed (`https://github.com/4zhmv6zvj2-afk/essay-writer/releases.atom`) and build the asset URLs from the latest `v<version>` tag under `https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v<version>/`.
2. Download the release `essay_writer-<version>.tar.gz` asset and `SHA256SUMS` into a temporary staging folder. **Never** download or use GitHub's `Source code (zip)` (or `Source code (tar.gz)`), which is not a release artifact listed in `SHA256SUMS`.
3. Verify the downloaded `essay_writer-<version>.tar.gz` SHA-256 checksum against `SHA256SUMS` (for example with `shasum -a 256` on macOS or `Get-FileHash -Algorithm SHA256` on Windows) **before unpacking**. If `SHA256SUMS` is missing, omits the archive entry, or fails verification, stop and report the error without unpacking.
4. Once verified, on macOS proceed to step 2 (the no-Xcode-popup check) and then step 3 (unpack and attach the plugin); on Windows, step 2 is macOS-only, so proceed directly to step 3.

### 2. Brand-New Mac No-Xcode-Popup Check

On a fresh Mac, invoking `/usr/bin/python3` triggers an Apple Command Line Tools ("Xcode") popup when developer tools are not installed. Never invoke `/usr/bin/python3` before checking whether a real Python 3.12+ or `uv` is already present.

1. Check quietly without touching `/usr/bin/python3`:
   - Look for `command -v uv`, `~/.local/bin/uv`, or an existing `.venv/bin/python`.
   - Look for `/opt/homebrew/bin/python3` or `/usr/local/bin/python3` (Homebrew or python.org installs).
   - Check `/usr/bin/python3` only if `xcode-select -p` exits with `0`.
2. Confirm any candidate Python is **3.12 or newer** using `--version`.

### 3. Unpack and Attach the Antigravity Plugin

Unpack the release archive into `~/Library/Application Support/EssayWriter/install` on macOS, or `%LOCALAPPDATA%\EssayWriter\install` on Windows.

- **If no real Python 3.12+ or `uv` exists (brand-new Mac or Windows PC, or older Python — primary zero-Python starter flow):**
  1. **On macOS, do not invoke `/usr/bin/python3`.** (The Stage 1 starter — `./bootstrap.sh` on macOS/Linux, or `powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1` on Windows — acquires pinned SHA-256-verified `uv` and Python `3.15` after `--install-python`. Running the starter with `--attach-antigravity` without a usable `.venv` and without `--install-python` prints `python_missing` or `python_too_old` with `needs_consent: true` and installs nothing.)
  2. Ask one plain-language yes/no question in the student's language, for example:
     *"Set up needs a private Python 3.15 helper on this computer (one-time download). Nothing already installed is changed. Continue?"*
  3. If the student says **No**, stop immediately and leave the computer unchanged.
  4. If the student says **Yes**, run the Stage 1 starter from the unpacked install folder:
     - macOS (`~/Library/Application Support/EssayWriter/install`):
       ```text
       ./bootstrap.sh --install-python --attach-antigravity
       ```
     - Windows (`%LOCALAPPDATA%\EssayWriter\install`):
       ```text
       powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1 --install-python --attach-antigravity
       ```
     Without invoking `/usr/bin/python3`, the Stage 1 starter downloads the pinned, SHA-256-verified `uv` archive into `.uv-bin/` when `uv` is missing, installs project-local Python `3.15` into `.uv-python/`, and hands off to `first_run.py` (which installs hash-pinned `requirements-build.txt` and `requirements-runtime.txt` first, installs the package with `--no-deps --no-build-isolation`, and writes `plugin.json`, `mcp_config.json` launching the default 8-tool `essay-writer` (7 writer tools: 6 essay workflow tools + standalone `camp_cite`) and `essay-writer --reviewer` (1 isolated reviewer tool) servers — with `--vnext` accepted as a compatibility alias — and `skills/essay-writer/SKILL.md` tailored to the 8-tool vNext surface under `~/.gemini/config/plugins/essay-writer` or `%USERPROFILE%\.gemini\config\plugins\essay-writer` without modifying `~/.gemini/config/config.json` or `.grok/config.toml`. On Windows, `mcp_config.json` launches `python.exe -P -m essay_writer` (and `-P -m essay_writer --reviewer`) to avoid locked `.exe` shim files during updates and prevent current-folder shadowing. Antigravity loads `skills/essay-writer/SKILL.md` on demand only during essay, report, or reflective diary chats rather than globally during coding chats, and re-attaching removes any older `rules/AGENTS.md` file.)
  5. **Manual `uv` fallback** (when automatic `uv` download is disabled via `MCP_BOOTSTRAP_NO_UV_DOWNLOAD=1` or when `uv` is already installed):
     - Install standalone `uv` (no Xcode Command Line Tools and no admin password required), then install the repository's `3.15` Python line:
       ```text
       uv python install 3.15
       ```
     - From `~/Library/Application Support/EssayWriter/install` (or `%LOCALAPPDATA%\EssayWriter\install` on Windows), run:
       ```text
       uv run --no-project --python 3.15 first_run.py --install-python --attach-antigravity
       ```

- **If a real Python 3.12+ (and `uv`, when provisioning) already exists:**
  1. Run `./bootstrap.sh --attach-antigravity` on macOS, `powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1 --attach-antigravity` on Windows (to reuse a warm `.venv`), or `<python> first_run.py --attach-antigravity` from the unpacked install folder. This installs hash-pinned `requirements-build.txt` and `requirements-runtime.txt` first and writes the Antigravity plugin.
  2. `<python> first_run.py` / `<python> first_run.py --install-python` applies only when Python 3.12+ (and `uv`, when provisioning) is already installed; running `python first_run.py --install-python` without `uv` returns `needs_uv` (exit `4`) with `tip` instead of downloading `uv`. If a project-local environment needs to be provisioned, ask once in plain language and rerun `./bootstrap.sh --install-python --attach-antigravity` (or `powershell -NoProfile -ExecutionPolicy Bypass -File .\bootstrap.ps1 --install-python --attach-antigravity` on Windows, or `<python> first_run.py --install-python --attach-antigravity` when `uv` is present).

Never install `grok` on the Mac or Windows PC. After the plugin is written, instruct the student to quit and reopen Antigravity (or toggle `[Essay Writer](customization://essay-writer)`) and start a new chat so the newly attached MCP server loads.

Keep student chat scannable using short headings, 1 to 3 brief sentences, concise bullets, or tables instead of long essay-style blocks in chat (Word `.docx` drafts stay normal academic prose). Present a plain-language Phase 1 brief summary right after `read_brief` and pause in Phase 1 only when the brief has real ambiguity or student choices. When guiding the student, use Antigravity's `ask_question` tool for questions, choices, and the streamlined 2-stop happy path (**Stop 1**: brief & argument plan approval combined with the optional Micro Writing Sheet — recommending `essay_research(action="approve_plan")` + `essay_draft(action="writing_sheet_create" | "writing_sheet_import")` first, with 1-click `essay_research(action="approve_plan", skip_writing_sheet=true)` second, and `essay_draft(action="writing_sheet_skip")` if skipped later; **Stop 2**: missing PDFs via `essay_research(action="check_pdfs")` only when needed; **Stop 4**: final draft approval via `essay_compile(action="approve_draft")` before `compile`, followed directly by the saved Word link and chat-only AI-Use Declaration with no post-compile finish popup) so the student gets clickable options plus the built-in `Other` self-type box: write any readable preview or summary in chat prose first, put the best default first labelled `(Recommended)` on unnumbered options (without adding a manual `Other` option or "select all that apply" wording), use `is_multi_select: true` when multiple choices can be selected together, present concrete choices rather than a bare yes/no for checkpoint confirmations, and treat `Skip` as not confirmed. (On MCP Form Elicitation–capable hosts, Stops 1, 3 (when opened), and 4 also open a native checkpoint popup automatically with chat fallback.) For fresh-context orchestration with no hardcoded model codenames, run Phase 2 parallel source screening via `run_workflow` or parallel fresh-context `invoke_subagent` calls (`Model="flash"`), draft one section at a time (`essay_draft(action="next_section")` -> `commit_section`) in fresh context (`Model="inherit"`), and run Phase 4 independent review (`essay_review(action="inspect")` -> `record_verdict` with matching `ir_sha256`, guarded by `review-stale-draft`) in strict fresh-context isolation (`Model="inherit"`). Batch independent read-only calls (`essay_system(action="health")`, `essay_project(action="list", view="continue")`, `essay_intake(action="read_brief")`, `essay_intake(action="voice_profile_read")`) in parallel—on guided resume, inspect `essay_project(action="list", view="continue")` and `essay_system(action="health")` in parallel first and call `essay_project(action="resume", essay_id=...)` once the active `essay_id` is known—include `"Download leftovers first"` (`essay_research(action="download_remaining")`) in Phase 2 missing-PDF choices, and never claim student approval before Stop 4.

### 4. Shared Folders and Optional Search Keys

1. **Deliverable folder (`Documents/Essay Bot`, OneDrive-aware on Windows):** Present the four-way choice via `ask_question` ("Word copies go to Documents/Essay Bot — OK, another folder, later, or skip.") and run `essay-writer --remember-mac-dir ok` when the student confirms (on Windows, this resolves the user's real Documents folder, including OneDrive-redirected `Documents\Essay Bot`).
2. **Shared local store:** Run `essay_system(action="setup")` using the shared local paths so `~/.essay-writer/setup.json` (`%USERPROFILE%\.essay-writer\setup.json` on Windows) and `setup.secrets.json` stay compatible with Antigravity App, DeepSeek Harness (`dsh`), and any local Grok Bot install:
   - App folder: `~/Library/Application Support/EssayWriter/app` (macOS) or `%LOCALAPPDATA%\EssayWriter\app` (Windows)
   - Knowledge vault: `~/Library/Application Support/EssayWriter/KB1` (macOS) or `%LOCALAPPDATA%\EssayWriter\KB1` (Windows)
   Confirm via `ask_question` with concrete choices before saving. Quick Start can also note that default OpenAlex search works out of the box and let the student acknowledge OpenAlex-only search (`acknowledge_skipped_searches=true`) right inside this initial setup confirmation when they prefer to skip optional search keys for now.
3. **Optional search keys & smarter paper filtering:** Walk through the optional helpers in plain language, using `ask_question` (`is_multi_select: true`) to pick which helpers to configure before launching `essay-writer --set-keys`:
   - **Consensus** key and plan (Free vs Pro/Teams/Deep/Enterprise) for academic paper search.
   - **Unpaywall** email for free open-access PDF lookup.
   - **OpenAlex** free key to raise the shared daily lookup limit.
   - **Optional smarter paper filtering (Decision Reranker):** Built-in free local paper ranking works out of the box; if the student wants optional neural paper filtering (in `auto` order: **Google AI Studio** `gemini-decision-2`, **TypeSafe AI** `jev-1.16.0`, **OpenRouter** with live lookup / `perplexity/pplx-decider-v1.3:free` fallback, or **Google Cloud** `gemini-decision-2`), follow `docs/decision-reranker-setup.md` and save credentials through the same private macOS or Windows popup.
   Never ask the student to paste API keys or emails into chat. Instead, run `essay-writer --set-keys` (or `essay-writer --set-keys --key openalex|unpaywall|consensus|google_cloud|gemini|typesafe|openrouter` for a single helper) quietly in the background to collect credentials through a private native popup (macOS dialog or Windows WinForms dialog) and save them locally to `~/.essay-writer/setup.secrets.json` (mode `0600` on POSIX, protected NTFS ACL on Windows), without exposing raw CLI flags to the student.
   If the student chooses to skip any of these without already confirming default OpenAlex-only search during Quick Start, explain what will be turned off or limited and ask one explicit confirmation before saving with `acknowledge_skipped_searches=true`.
4. **Set-once Voice Profile:** To keep first-run setup lightweight, the set-once Voice Profile offer can wait until right before Phase 3 drafting (or whenever the student asks to set or update their writing level): check `essay_intake(action="voice_profile_read")` and offer an `ask_question` choice: drop 1–2 past essays (`.docx`) to match their writing level, use the `Plain & Direct (ESL-friendly)` preset, or skip to use the standard academic level, then save via `essay_intake(action="voice_profile_save")`.
5. **Combined Stop 1 & Micro Writing Sheet:** At Stop 1, offer one confirmation card with `(Recommended)` approving the plan (`essay_research(action="approve_plan")`) and opening a 1-page `writing-sheet.docx` in Microsoft Word for typing or Microsoft Word Dictate (`essay_draft(action="writing_sheet_create")`, imported via `essay_draft(action="writing_sheet_import")` as the live Voice Anchor, or filled in the Companion UI Writing Sheet tab) first, and 1-click approving and skipping the sheet (`essay_research(action="approve_plan", skip_writing_sheet=true)`) second (with `essay_draft(action="writing_sheet_skip")` still available if skipped later) while keeping plain academic style checks active automatically.

## Interactive Companion UI

Inside Antigravity App, Essay Writer also provides a live 4-tab Companion UI (**Progress & Review**, **Citations & Sources**, **Writing Sheet**, and **Draft**) synced to your saved essay. It supports English, Hong Kong Traditional Chinese (`zh-HK`), Cantonese (`yue`, using `zh-HK` UI chrome with optional `*_localized` student-language content), and Simplified Chinese (`zh-CN`) while keeping citations, references, and PDF quotes in academic English. See [companion-ui.md](companion-ui.md) for all four tabs and technical details.

![Progress and Review companion tab](images/ui-progress-review.png)

![Draft companion tab](images/ui-draft-studio.png)

## Updating Essay Writer (Zero-Terminal)

Students do not need Terminal or GitHub to update to a newer release. Open **Antigravity App** and ask in plain language (in any language you prefer):

> Check if there is a newer version of Essay Writer and update it for me. Ask before installing anything and do not ask me to open Terminal.

Behind the scenes, on the default vNext plugin Antigravity checks and applies updates directly via `essay_system(action="update")` (and on legacy installs runs `~/Library/Application Support/EssayWriter/install/.venv/bin/essay-writer --check-update` on macOS or `%LOCALAPPDATA%\EssayWriter\install\.venv\Scripts\python.exe -P -m essay_writer --check-update` on Windows quietly), asks for one-click confirmation via `ask_question`, and then runs `essay_system(action="update", mode="apply", confirm=true)` (or `essay-writer --update`). The updater verifies `SHA256SUMS`, installs the new release into the existing `.venv`, automatically refreshes `~/.gemini/config/plugins/essay-writer` (`%USERPROFILE%\.gemini\config\plugins\essay-writer` on Windows: `plugin.json`, `mcp_config.json`, and `skills/essay-writer/SKILL.md`), and leaves saved essays, settings, keys, and `Documents/Essay Bot` untouched. After updating, quit and reopen Antigravity (or toggle `[Essay Writer](customization://essay-writer)`) and start a new chat so the updated MCP server loads.

## Moving an Essay Between Grok Bot and Antigravity App

If you started an essay in **Grok Bot** (for example on a cloud workspace) and want to continue in **Antigravity App** on your Mac or Windows PC, or move work back, you do not need Terminal, PowerShell, or folder paths. Attach the handoff zip when importing and ask in plain language (in any language you prefer):

- **Export:** *"Export my current essay so I can continue it in Grok Bot (or Antigravity App)."*
- **Import:** *"Continue my essay from this attached handoff zip."*

Behind the scenes, Antigravity calls `essay_project(action="export" | "import")` to verify the archive and preserve your progress, sources, brief, and notes without overwriting existing versions.
