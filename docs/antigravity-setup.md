# Setting Up Essay Writer in Antigravity App (Mac)

This guide helps a student on a Mac use Essay Writer inside Antigravity App without opening Terminal, editing JSON or `.env` files, or configuring MCP by hand. It shares `~/.essay-writer/setup.json` and `~/Documents/Essay Bot` with any local Grok Bot install, so essays and Word files stay compatible across both apps.

## Student Quick Start

You do not need to visit GitHub Releases, pick release assets, download a `.tar.gz` file, or open Terminal. Open **Antigravity App** on your Mac, start a new chat, and paste this prompt:

> Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Antigravity App on my Mac (follow `docs/antigravity-setup.md`). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.

You can write in any language, and Antigravity will reply in the language you use.

### Offline or Manual Archive Fallback

If you already downloaded `essay_writer-<version>.tar.gz` (or a release zip) from GitHub Releases or received it offline, open **Antigravity App**, attach or mention the archive, and paste this prompt:

> Please set up Essay Writer from the attached release archive in Antigravity App on my Mac. Ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.

## Operator Instructions (For Antigravity)

Run these steps quietly in the background. Keep every student-facing message in plain language matching the student's language, with no raw CLI flags, internal tool names, or config paths unless the student asks.

### 1. Fetch and Verify the Latest Release (Zero-GitHub Path)

When the student did not attach an archive, fetch the latest release quietly in the background (if the student already attached `essay_writer-<version>.tar.gz` or a release zip, skip straight to step 2):

1. Query `https://api.github.com/repos/4zhmv6zvj2-afk/essay-writer/releases/latest` to find the latest release tag and asset URLs. If the API is blocked or rate-limited, fall back to the public releases feed (`https://github.com/4zhmv6zvj2-afk/essay-writer/releases.atom`) and build the asset URLs from the latest `v<version>` tag under `https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v<version>/`.
2. Download the release `essay_writer-<version>.tar.gz` asset and `SHA256SUMS` into a temporary staging folder. **Never** download or use GitHub's `Source code (zip)` (or `Source code (tar.gz)`), which is not a release artifact listed in `SHA256SUMS`.
3. Verify the downloaded `essay_writer-<version>.tar.gz` SHA-256 checksum against `SHA256SUMS` (for example with `shasum -a 256` on macOS) **before unpacking**. If `SHA256SUMS` is missing, omits the archive entry, or fails verification, stop and report the error without unpacking.
4. Once verified, proceed to step 2 (the no-Xcode-popup check) and step 3 (unpack and attach the plugin).

### 2. Brand-New Mac No-Xcode-Popup Check

On a fresh Mac, invoking `/usr/bin/python3` triggers an Apple Command Line Tools ("Xcode") popup when developer tools are not installed. Never invoke `/usr/bin/python3` before checking whether a real Python 3.12+ or `uv` is already present.

1. Check quietly without touching `/usr/bin/python3`:
   - Look for `command -v uv`, `~/.local/bin/uv`, or an existing `.venv/bin/python`.
   - Look for `/opt/homebrew/bin/python3` or `/usr/local/bin/python3` (Homebrew or python.org installs).
   - Check `/usr/bin/python3` only if `xcode-select -p` exits with `0`.
2. Confirm any candidate Python is **3.12 or newer** using `--version`.

### 3. Unpack and Attach the Antigravity Plugin

- **If a real Python 3.12+ already exists:**
  1. Unpack the release archive into `~/Library/Application Support/EssayWriter/install`.
  2. Run `<python> first_run.py --attach-antigravity` from the unpacked release directory. This installs hash-pinned `requirements-runtime.txt` first and writes the Antigravity plugin.
  3. If `first_run.py` reports that a project-local environment needs to be provisioned, ask once in plain language and rerun with `--install-python --attach-antigravity`.

- **If no real Python 3.12+ exists (brand-new Mac or older Python):**
  1. **Do not invoke `/usr/bin/python3`.**
  2. Ask one plain-language yes/no question in the student's language, for example:
     *"Set up needs a private Python 3.15 helper on this Mac (one-time download). Nothing already installed is changed. Continue?"*
  3. If the student says **No**, stop immediately and leave the Mac unchanged.
  4. If the student says **Yes**:
     - Install standalone `uv` (no Xcode Command Line Tools and no admin password required).
     - Install the repository's `3.15` Python line:
       ```text
       uv python install 3.15
       ```
     - Unpack the release archive into `~/Library/Application Support/EssayWriter/install` and run:
       ```text
       uv run --no-project --python 3.15 first_run.py --install-python --attach-antigravity
       ```
       (`first_run.py` installs hash-pinned `requirements-runtime.txt` first and writes `plugin.json`, `mcp_config.json` launching the default 7-tool `essay-writer` and `essay-writer --reviewer` servers — with `--vnext` accepted as a compatibility alias — and `skills/essay-writer/SKILL.md` tailored to the 7-tool vNext surface under `~/.gemini/config/plugins/essay-writer` without modifying `~/.gemini/config/config.json` or `.grok/config.toml`. Antigravity loads `skills/essay-writer/SKILL.md` on demand only during essay, report, or reflective diary chats rather than globally during coding chats, and re-attaching removes any older `rules/AGENTS.md` file.)

Never install `grok` on the Mac. After the plugin is written, instruct the student to quit and reopen Antigravity (or toggle `[Essay Writer](customization://essay-writer)`) and start a new chat so the newly attached MCP server loads.

Keep student chat scannable using short headings, 1 to 3 brief sentences, concise bullets, or tables instead of long essay-style blocks in chat (Word `.docx` drafts stay normal academic prose). When guiding the student, use Antigravity's `ask_question` tool for questions, choices, and Confirm gates so the student gets clickable options plus the built-in `Other` self-type box: write any readable preview or summary in chat prose first, put the best default first labeled `(Recommended)` on unnumbered options (without adding a manual `Other` option or "select all that apply" wording), use `is_multi_select: true` when multiple choices can be selected together, present concrete choices rather than a bare yes/no for Confirm gates, and treat `Skip` as not confirmed. For mixed portable orchestration with no hardcoded model codenames, prefer a two-tier `run_workflow` at Stage 4a and Stage 4b (`flash_lite` screening and structured extraction over cached `extracted_text` with `page_image` checks only when needed, then `flash` synthesis, falling back to 3 to 4 parallel fresh-context `invoke_subagent` calls using `Model="flash"`), offer a Confirm-gated Post-4b 3-worker debate `swarm` (`advocate`, `challenger`, and `brief-auditor`, triggered strictly by argumentative tension and genre—never by word count—skipped on reflective diaries, purely descriptive reports, or `student-outline.md` / `student-outline/` locked outlines, and killed before Stage 5), keep Stage 5 drafting and Stage 8 editing on a single main writer (`Model="inherit"`), keep Stage 6 early independent review (`essay_review`) on a fresh-context `invoke_subagent` (`Model="flash"`), and run Stage 9 final opened-Word independent review (`essay_review`) in strict fresh-context isolation via a fresh Stage 9 `invoke_subagent` (`Model="inherit"`), with any isolated 3-worker review `swarm` (`claim-auditor`, `craft-spotter`, and `rubric-marker`, selecting lighter roles and an optional cross-model strong tier for `rubric-marker` via `swarm(action="models")` and killing workers right after `essay_review` records the verdict) always spawned inside a fresh Stage 9 `invoke_subagent` on its own clean board rather than reusing the main chat's swarm board. Batch independent read-only calls (`essay_health`, `essay_projects`, `essay_files`, `essay_gates`, `essay_voice_profile(action="read")`) in parallel—on guided resume, inspect `essay_projects(view="continue")` and `essay_health` in parallel first and call `essay_gates(essay_id=...)` only once an active drafting `essay_id` is known—include `"Download leftovers first"` (`essay_download_remaining`, after Stage 4a confirm) in Stage 4a paywall choices, pair adjacent preview calls in one confirmation turn when valid, include `"essay_id"` in `draft` dicts, check advisory `failed_gates` on `essay_draft_validate`, and respect every required Confirm gate by passing `previewFingerprint` + `cardAction` on stage saves (noting the Stage 5 `essay_stage` auto-save exception, which saves on preview and starts Stage 6 with no Confirm card; all other stage and write saves still require Confirm).

### 4. Shared Folders and Optional Search Keys

1. **Deliverable folder (`~/Documents/Essay Bot`):** Present the four-way choice via `ask_question` ("Word copies go to Documents/Essay Bot — OK, another folder, later, or skip.") and run `essay-writer --remember-mac-dir ok` when the student confirms.
2. **Shared local Mac store:** Run `essay_setup` using the shared local Mac paths so `~/.essay-writer/setup.json` and `setup.secrets.json` stay compatible with both Antigravity App and any local Grok Bot install:
   - App folder: `~/Library/Application Support/EssayWriter/app`
   - Knowledge vault: `~/Library/Application Support/EssayWriter/KB1`
   Confirm via `ask_question` with concrete choices before saving (`step="preview"` then `step="save"`). Quick Start can also note that default OpenAlex search works out of the box and let the student acknowledge OpenAlex-only search (`acknowledge_skipped_searches=true`) right inside this initial setup confirmation when they prefer to skip optional search keys for now.
3. **Optional search keys:** Walk through the optional helpers in plain language, using `ask_question` (`is_multi_select: true`) to pick which helpers to configure before launching `essay-writer --set-keys`:
   - **Consensus** key and plan (Free vs Pro/Teams/Deep/Enterprise) for academic paper search.
   - **Unpaywall** email for free open-access PDF lookup.
   - **OpenAlex** free key to raise the shared daily lookup limit.
   Never ask the student to paste API keys or emails into chat. Instead, run `essay-writer --set-keys` (or `essay-writer --set-keys --key openalex|unpaywall|consensus` for a single helper) quietly in the background to collect credentials through a private macOS dialog and save them locally to `~/.essay-writer/setup.secrets.json` (mode `0600`), without exposing raw CLI flags to the student.
   If the student chooses to skip any of these without already confirming default OpenAlex-only search during Quick Start, explain what will be turned off or limited and ask one explicit confirmation before saving with `acknowledge_skipped_searches=true`.
4. **Set-once Voice Profile:** To keep first-run setup lightweight, the set-once Voice Profile offer can wait until right before Stage 5 (or whenever the student asks to set or update their writing level): check `essay_voice_profile` (`action="read"`) and offer an `ask_question` choice: drop 1–2 past essays (`.docx`) to match their writing level, use the `Plain & Direct (ESL-friendly)` preset, or skip to use the standard academic level, then save via `essay_voice_profile` (preview then Confirm).
5. **Stage 5 writing choice:** Before drafting at Stage 5 (when no student outline already locks the prose), offer an `ask_question` choice between creating a 1-page `writing-sheet.docx` in Microsoft Word for typing or Microsoft Word Dictate (`essay_writing_sheet` `action="create"`, preview then Confirm, opened in Word and imported back via `essay_writing_sheet` `action="import"` so the student's headings and prose stay locked) or writing a voice-matched first draft respecting any saved voice profile.

## Updating Essay Writer (Zero-Terminal)

Students do not need Terminal or GitHub to update to a newer release. Open **Antigravity App** and ask in plain language (in any language you prefer):

> Check if there is a newer version of Essay Writer and update it for me. Ask before installing anything and do not ask me to open Terminal.

Behind the scenes, on the default vNext plugin Antigravity checks and applies updates directly via `essay_system(action="update")` (and on legacy installs runs `~/Library/Application Support/EssayWriter/install/.venv/bin/essay-writer --check-update` quietly), asks for one-click confirmation via `ask_question`, and then runs `essay_system(action="update", mode="apply", confirm=true)` (or `essay-writer --update`). The updater verifies `SHA256SUMS`, installs the new release into the existing `.venv`, automatically refreshes `~/.gemini/config/plugins/essay-writer` (`plugin.json`, `mcp_config.json`, and `skills/essay-writer/SKILL.md`), and leaves saved essays, settings, keys, and `~/Documents/Essay Bot` untouched. After updating, quit and reopen Antigravity (or toggle `[Essay Writer](customization://essay-writer)`) and start a new chat so the updated MCP server loads.

## Moving an Essay Between Grok Bot and Antigravity App

If you started an essay in **Grok Bot** (for example on a cloud workspace) and want to continue in **Antigravity App** on your Mac, or move work back, you do not need Terminal or folder paths. Attach the handoff zip when importing and ask in plain language (in any language you prefer):

- **Export:** *"Export my current essay so I can continue it in Grok Bot (or Antigravity App)."*
- **Import:** *"Continue my essay from this attached handoff zip."*

Behind the scenes, Antigravity calls `essay_handoff` (`action="export"` or `action="import"`, preview then Confirm) to verify the archive and preserve your progress, sources, brief, and notes without overwriting existing versions.
