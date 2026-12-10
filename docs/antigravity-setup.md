# Setting Up Essay Writer in Antigravity App (Mac)

This guide lets a student on a Mac use Essay Writer inside Antigravity App without opening Terminal, editing JSON or `.env` files, or configuring MCP by hand. It shares `~/.essay-writer/setup.json` and `~/Documents/Essay Bot` with any local Grok Bot install so essays and Word files stay compatible across both apps.

## Student Quick Start (Copy-Ready Starter Prompts)

Download the latest release archive (`.zip`), open **Antigravity App**, attach or mention the archive, and paste one of the prompts below.

### English

> Please set up Essay Writer from the attached release zip in Antigravity App on my Mac. Ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.

### 中文 (Chinese)

> 请帮我在 Mac 上的 Antigravity App 里安装并设置附件压缩包中的 Essay Writer。安装或保存任何文件夹前请用简单的是/否向我确认，全程用通俗中文沟通，不要让我打开终端（Terminal）或手动修改配置文件。

---

## Operator Instructions (For Antigravity)

Follow these steps silently in the background, keeping all student-facing messages in plain English or Chinese with no raw CLI flags, tool names, or config paths unless the student asks.

### 1. Brand-New Mac No-Xcode-Popup Check

On a fresh Mac, running `/usr/bin/python3` triggers an Apple Command Line Tools ("Xcode") popup when developer tools are not installed. **Never invoke `/usr/bin/python3` before checking whether a real Python 3.12+ or `uv` is already present.**

1. Check silently without touching `/usr/bin/python3`:
   - Check `command -v uv`, `~/.local/bin/uv`, or existing `.venv/bin/python`.
   - Check `/opt/homebrew/bin/python3` or `/usr/local/bin/python3` (Homebrew / python.org installs).
   - Only check `/usr/bin/python3` if `xcode-select -p` succeeds with exit code `0`.
2. Verify any candidate Python is **3.12 or newer** using `--version`.

### 2. Unpack and Attach the Antigravity Plugin

- **If a real Python 3.12+ already exists:**
  1. Unpack the release archive into `~/Library/Application Support/EssayWriter/install`.
  2. Run `<python> first_run.py --attach-antigravity` from the unpacked release directory (which installs hash-pinned `requirements-runtime.txt` through `first_run.py` and writes the Antigravity plugin).
  3. If `first_run.py` reports that a project-local environment needs to be provisioned, ask once in plain language and rerun with `--install-python`.

- **If no real Python 3.12+ exists (brand-new Mac or older Python):**
  1. **Do NOT invoke `/usr/bin/python3`.**
  2. Ask one plain-language yes/no question in the student's language:
     - English: *"Set up needs a private Python 3.15 helper on this Mac (one-time download). Nothing already installed is changed. Continue?"*
     - 中文：*“首次设置需要在这个 Mac 上下载一个专用的 Python 3.15 小助手（仅需一次），不会改动系统里已安装的任何软件。要继续吗？”*
  3. If the student says **No**, stop immediately and leave the Mac unchanged.
  4. If the student says **Yes**:
     - Install standalone `uv` (no Xcode Command Line Tools and no admin password required).
     - Install the repository's `3.15` Python line via:
       ```text
       uv python install 3.15
       ```
     - Unpack the release archive into `~/Library/Application Support/EssayWriter/install` and run:
       ```text
       uv run --python 3.15 first_run.py --attach-antigravity
       ```
       (`first_run.py` installs hash-pinned `requirements-runtime.txt` first and writes `plugin.json`, `mcp_config.json`, and `rules/AGENTS.md` under `~/.gemini/config/plugins/essay-writer` without modifying `~/.gemini/config/config.json` or `.grok/config.toml`.)

- **Never install `grok` on the Mac.**
- After the plugin is written, you may share `[Essay Writer](customization://essay-writer)` if the student wants to view or toggle the plugin in Antigravity Customizations.

### 3. Shared Folders and Optional Search Keys

1. **Deliverable folder (`~/Documents/Essay Bot`):** Show the four-way choice ("Word copies go to Documents/Essay Bot — OK, another folder, later, or skip.") and run `essay-writer --remember-mac-dir ok` when the student confirms.
2. **Shared local Mac store:** Run `essay.setup` using the shared local Mac paths so `~/.essay-writer/setup.json` and `setup.secrets.json` work seamlessly with both Antigravity App and any local Grok Bot install:
   - App folder: `~/Library/Application Support/EssayWriter/app`
   - Knowledge vault: `~/Library/Application Support/EssayWriter/KB1`
   Ask one plain-language yes/no question before saving (`step="preview"` then `step="save"`).
3. **Optional search keys:** Walk through the optional helpers in plain language:
   - **Consensus** key and plan (Free vs Pro/Teams/Deep/Enterprise) for academic paper search.
   - **Unpaywall** email for free open-access PDF lookup.
   - **OpenAlex** free key to raise the shared daily lookup limit.
   If the student chooses to skip any of these, explain what will be turned off or limited and ask one explicit confirmation before saving with `acknowledge_skipped_searches=true`.

---

## Moving an Essay Between Grok Bot and Antigravity App

If you started an essay in **Grok Bot** (for example on a cloud workspace) and want to continue in **Antigravity App** on your Mac—or move work back—you do not need Terminal or folder paths. Just attach the handoff zip (when importing) and say in plain English or Chinese:

- **English (pack / export):** *"Pack my current essay so I can continue it in Grok Bot (or Antigravity App)."*
- **English (continue / import):** *"Continue my essay from this attached handoff zip."*
- **中文（打包导出）：** *“帮我把这篇论文当前的进度打包，方便带到 Grok Bot 或 Antigravity App 继续写。”*
- **中文（导入继续）：** *“请根据附件里的论文交接压缩包，帮我恢复并继续这篇论文。”*

Behind the scenes, Antigravity uses `essay.handoff` (`action="export"` or `action="import"` with preview then Confirm) to verify the bundle and preserve your progress, sources, brief, and notes without overwriting existing versions.
