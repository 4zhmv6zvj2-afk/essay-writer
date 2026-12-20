# Essay Writer

[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/4zhmv6zvj2-afk/essay-writer/badge)](https://securityscorecards.dev/viewer/?uri=github.com/4zhmv6zvj2-afk/essay-writer)
[![CI](https://github.com/4zhmv6zvj2-afk/essay-writer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/4zhmv6zvj2-afk/essay-writer/actions/workflows/ci.yml)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/16338/badge)](https://www.bestpractices.dev/projects/16338)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-AGPL--3.0--only-blue)

Essay Writer helps university students research real journal articles, books, and reports, write in their own voice, check quotes and citations against the actual files opened on their computer, and produce a Microsoft Word document — all locally on their Mac or Linux machine. It also includes **Camp Cite**, a standalone referencing helper for generating, checking, and converting references in UK Harvard (Cite Them Right, 13th ed.), Australian Harvard (UNSW), and APA 7th Edition.

## At a Glance

| Area | Summary |
| --- | --- |
| **Platforms** | macOS and Linux (no native Windows support — cross-process locking requires POSIX `fcntl`). |
| **Defaults vs. add-ons** | Zero API keys required out of the box (free OpenAlex search and deterministic local checks); optional keys and an Unpaywall email unlock Consensus, Unpaywall PDF lookup, higher OpenAlex budgets, and Decision AI / reranker models. |
| **Referencing styles** | 3 styles — UK Harvard (Cite Them Right, 13th ed.), Australian Harvard (UNSW), and APA 7th Edition — plus standalone **Camp Cite**. |
| **Workflow** | 5-phase flow (`INGEST_CONTRACT` → `EVIDENCE_GRAPH` → `MICRO_SHEET_AND_DRAFTING` → `VERIFY_AND_REVISE` → `COMPILE`, reaching `COMPLETE`) with 3–4 short student stops. |
| **Output** | Microsoft Word (`.docx`) essays only (not PDF or LaTeX), alongside companion findings, comments, provenance, and (on V2+) Track Changes files. |

## Quick Start

### Antigravity App (Mac, zero-terminal)

If you use **Antigravity App** on macOS, you can install and set up Essay Writer in one step — no GitHub downloads, no Terminal, and no config files. Open **Antigravity App** and paste:

```text
Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Antigravity App on my Mac (follow docs/antigravity-setup.md). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.
```

For manual or offline install notes, see [docs/antigravity-setup.md](docs/antigravity-setup.md).

### DeepSeek Harness (`dsh`)

If you use **DeepSeek Harness**, attach the local plugin bundle with `essay-writer --attach-dsh` (add `--dsh-profile NAME`, `--plugin-dir FOLDER`, or `--no-reviewer` as needed). It mounts `essay_writer` and `essay_reviewer` over stdio, writes zero secrets to disk, and shares `~/.essay-writer` settings and keys. See [docs/dsh-setup.md](docs/dsh-setup.md).

### Other standard MCP hosts (macOS & Linux)

Download and extract a verified `.tar.gz` sdist release archive (`essay_writer-<version>.tar.gz`) and run `./bootstrap.sh` (which creates `.venv/bin/essay-writer`; or, from a git checkout, run `uv sync --extra dev`), then point your MCP host at the absolute `.venv/bin/essay-writer` binary for both the writer server and the isolated `--reviewer` server:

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

- **Directly verified hosts:** Antigravity App (macOS, `MCP 2026-07-28`), Grok Bot (`MCP 2025-11-25`), DeepSeek Harness / `dsh` (`MCP 2026-07-28`).
- **Standard MCP (`stdio`, `MCP 2025-11-25` floor + `MCP 2026-07-28`):** Compatible with other local stdio MCP clients (e.g. Claude Desktop, Claude Code, Codex CLI, Cherry Studio, Cursor, LM Studio).

Native Windows is not supported. To enable optional search or Decision AI keys via environment variables on Linux (or other non-macOS hosts), see [docs/decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables](docs/decision-reranker-setup.md#linux-and-windows-non-macos-environment-variables).

## What you get

- **Real sources, checked page-by-page:** Every citation comes from a real journal article, book, or report opened on your computer — no invented sources, quotes, or page numbers.
- **Your own voice:** Optionally match 1–2 past essays and jot a few rough points (typed or dictated) on a 1-page writing sheet before drafting starts.
- **Fact & mark-scheme feedback:** Checks quotes, page numbers, and paraphrased claims against your opened sources, with plain feedback against your mark scheme — never fake grades.
- **Word files & standalone referencing:** Exports formatted `.docx` essays (and generates, checks, or converts standalone reference lists via **Camp Cite**) in [UK Harvard (13th ed.)](docs/referencing-harvard.md), [Australian Harvard](docs/referencing-harvard-au.md), or [APA 7th](docs/referencing-apa.md).
- **Easy revisions & tutor comments:** Finished versions stay archived; upload an edited or tutor-commented Word file to start Version 2 with a Track Changes copy.

## Optional MCP AI features (decision & reranker models)

Essay Writer runs locally with free, rule-based checks out of the box — no extra accounts needed. If you want deeper source screening and verification built directly into the Essay Writer MCP server, you can turn on its optional **decision and reranker model** features ([setup guide](docs/decision-reranker-setup.md), [verification methodology](docs/verification-methodology.md), [calibration report](docs/decision-calibration-report.md)).

Unlike a chat AI that writes long replies, decision and reranker models score a fixed set of choices by **probability** — for example, checking a sentence in your essay against the article you cited and returning *Supported: 8% / Overstated: 12% / Contradicted: 80%* so Essay Writer knows to flag it. Because the model only returns a few short probability scores, checks stay fast and low-cost:

- **Smarter reading selection:** Ranks search results by how well each journal article actually answers your essay question, filtering out off-topic keyword matches.
- **Early outline check (optional):** Flags high-confidence cases where a reading you opened contradicts a point in your outline before you start drafting.
- **Text, chart, and table verification (optional; PDF chart and table checks are beta / experimental):** Checks cited sentences in your draft directly against the text, charts, and tables inside your saved readings, and flags suspicious hidden instructions in downloaded files.

## Using Essay Writer (students)

Once Essay Writer is installed, just start a new chat and share your assignment brief. Full details live in [docs/workflow.md](docs/workflow.md) and [docs/academic-writing-helpers.md](docs/academic-writing-helpers.md).

Every essay moves through five simple steps with 3–4 short stops (Stops 1, 3, and 4 open native popups on popup-capable hosts; Stop 2 appears only when key PDFs are missing or paywalled):

1. **Share your brief & mark scheme:** Drop in your assignment brief, mark scheme, and (optionally) 1–2 past essays. Essay Writer confirms your question, format (essay, report, or reflective diary), word limit, headings, and referencing style.
2. **Gather real sources & approve the plan:** Essay Writer searches academic databases, downloads open-access journal articles and reports, and highlights where sources disagree. *(**Stop 2 — Missing PDFs, only if needed:** If key readings are behind a university paywall or missing full text, you'll get a short list to drop into chat or continue with the opened sources already found.)* **Stop 1 — Brief & plan:** Review and approve your outline before writing begins.
3. **Add your rough points & draft:** **Stop 3 — Micro Writing Sheet:** Jot 2–6 quick rough points on a 1-page Word writing sheet (or skip it), then draft section by section with page-accurate citations and word-count checks.
4. **Verify & review:** Essay Writer checks every quote, page number, spelling/acronym consistency, and paraphrased claim against your opened sources, then runs an independent read-only review against your mark scheme. If you revise a finished draft later, your tutor's Word comments turn into a checklist.
5. **Approve & get your Word file:** **Stop 4 — Final draft approval:** Read the reviewed draft and approve it to generate your final Word document (`.docx`) plus companion findings, notes, and provenance files — and never submits work.

Essays export as Microsoft Word (`.docx`) files (not PDF or LaTeX), alongside companion findings, comments, provenance, and (on V2+) Track Changes files, using **Harvard (Cite Them Right, UK, 13th ed.)** ([docs/referencing-harvard.md](docs/referencing-harvard.md)), **Harvard (Australian / UNSW)** ([docs/referencing-harvard-au.md](docs/referencing-harvard-au.md)), or **APA 7th Edition** ([docs/referencing-apa.md](docs/referencing-apa.md)).

The chat tells you the exact folder where your file was saved and does not invent a Documents path:

- When a Mac folder was chosen at setup, files copy to `Documents/Essay Bot/<module>/<essay id>/` (or the custom folder you chose).
- Otherwise, files stay in your local essay folder under `Essay-writer/<module>/versions/<n>/`.

## Academic integrity

Essay Writer researches and opens sources on disk, anchors writing to your own rough notes or past samples, checks citations against opened files, and runs an independent review before creating `.docx` files. It can also draft a chat-only AI-Use Declaration for your university's disclosure form (never inserted into your submission file). It does not judge university policy and never submits coursework.

- **Student responsibility:** Using a drafting tool without disclosure, or where a course forbids it, is the student's decision and responsibility. The tool does not police usage, and the maintainer does not endorse undeclared submission.
- **Built-in checkpoints:** You approve the brief and section plan before drafting, supply or skip a writing sheet, and approve the reviewed draft before final Word export.
- **Course rules:** If your course prohibits generative assistance, do not use this tool.

## Updating

Ask in chat to check for or install updates — no Terminal needed. Your saved essays, settings, and Word files stay untouched. Start a new chat after updating so the app loads the new version.

---

## Under the hood (operators, security reviewers, and developers)

- **8-tool single-database MCP surface (7-tool writer server + 1 isolated reviewer server).** Bare `essay-writer` launches the 7-tool stateless writer server (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`) backed by one cloud-sync-safe `sequence.db` file, and `essay-writer --reviewer` launches the isolated `essay_review` server (read-only manuscript inspection with verdict-only writes; `--vnext` and `--vnext --reviewer` remain accepted CLI compatibility aliases).
- **Five-phase state machine:** Every essay progresses deterministically through `INGEST_CONTRACT` → `EVIDENCE_GRAPH` → `MICRO_SHEET_AND_DRAFTING` → `VERIFY_AND_REVISE` → `COMPILE`, producing `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, `<module>-provenance.json`, and (on V2+) `<module>-track-changes-v<N-1>-to-v<N>.docx`.
- **Isolated independent reviewer.** `essay-writer --reviewer` serves one tool, `essay_review`, opening `sequence.db` read-only (`?mode=ro` + `PRAGMA query_only = ON`) during manuscript inspection and writing only sealed verdicts and provenance events via `record_verdict`. Final Word compilation refuses until the separate reviewer seals a `PASS` verdict matching the exact saved draft hash (`ir_sha256`).
- **Durable confirmations with native popups.** Stops 1, 3, and 4, plus roll-forward and archived-module reopen, open native MCP Form Elicitation popups on popup-capable hosts backed by durable `pending_tx` previews in `sequence.db` (with chat fallback and no time expiry via `essay_project(action="resume")`; stale previews refuse cleanly with `tx-stale`). See [docs/workflow.md](docs/workflow.md).
- **Single-file persistence & read-only legacy safety.** Every new essay writes solely to `sequence.db` (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, zero lingering `-wal`/`-shm` sidecars in iCloud Drive, OneDrive, or Dropbox) plus visible essay files (briefs, PDFs, `writing-sheet.docx`, compiled Word outputs). Pre-update older-format folders without `sequence.db` appear as **Previous version (read-only)** and are never altered (`legacy-format-readonly`). Antigravity App (`--attach-antigravity`), DeepSeek Harness (`--attach-dsh`), and any local Grok Bot install share `~/.essay-writer/setup.json` and `~/Documents/Essay Bot`, and essays move between hosts via `essay_project(action="export" | "import")`.
- **Camp Cite referencing engine (`camp_cite`).** Isolated stdlib-only referencing engine supporting `harvard_ctr` (Cite Them Right, 13th ed.), `harvard_au` (UNSW / Australian Harvard), and `apa7` (APA 7th Edition) across 17 official-handbook source types — offline by default (optional opt-in Crossref/OpenAlex lookup), with citation-reference linkage, ordering, missing-year, cross-style, and strict CTR 13th lints, plus surgical OpenXML `.docx` conversion.
- **Optional decision & reranker models.** Built-in local ranking and deterministic checks run free out of the box; opt-in providers (via private `essay-writer --set-keys` dialogs on macOS or env config elsewhere) enable neural discovery reranking, Stop 1 plan contradiction checks, two-lane text + visual (PDF/PNG) claim grounding, and non-blocking prompt-injection sentinels. See [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md), [docs/verification-methodology.md](docs/verification-methodology.md), and [docs/decision-calibration-report.md](docs/decision-calibration-report.md).
- **Prompt-driven and packaged locally.** Runtime instructions, Antigravity skill rules, and referencing guides live in `src/essay_writer/prompts/`, `src/essay_writer/runtime/`, and `src/camp_cite/` and ship inside the package rather than being fetched at runtime.
- **Published as source.** Students and operators can inspect everything that runs on their computer and verify that any release matches this repository.

### CLI updates & proxy egress

From the command line (or on headless operator hosts):

```text
essay-writer --check-update
essay-writer --update
```

`--check-update` queries the GitHub Releases API for the newest version (falling back to the public releases feed if blocked or rate-limited). `--update` downloads the release archive, verifies its SHA-256 checksum against `SHA256SUMS` (with opt-in Sigstore verification via `--verify-signature` when `cosign` is on `PATH`; see [Verify a release](#verify-a-release)), installs the hash-pinned runtime and updated package, and runs a health check. If runtime requirements succeed and a later step fails, the updater reports that the environment changed without rolling back. Your essay workspace (`/workspace/Essay-writer` on Grok Bot, or `~/Library/Application Support/EssayWriter` on Mac) and saved setup stay untouched.

On hosts whose proxy resolves external domains to the standard fake-IP range, set `ESSAY_WRITER_TRUSTED_EGRESS` to a subnet of `198.18.0.0/15` in the environment or setup secrets file. Any invalid token or out-of-range subnet disables the opt-in. Proxies using other ranges such as `10.0.0.0/8` or `100.64.0.0/10` are not supported. Leave this setting empty everywhere else.

If you run from a git checkout, update with `git pull`; `--update` refuses a source checkout unless you pass `--force` to replace it with a release package.

## What it is not

- **Not a submission service.** Essay Writer never submits work.
- **Not a hosted service.** There is no central server, user account, or bundled API key; it runs locally as an MCP process.
- **Not a general-purpose Word processor or reference manager.**
- **Not on PyPI.** Releases ship as source archives and verifiable build artifacts on GitHub.

## Citation policy

When the assignment states no source count, cited sources are capped at 12 distinct works per 1,000 words. When the brief states a higher count, that stated count becomes the cap instead of adding to the 12-per-1,000 rate.

Every cited source must be opened from a real file on disk inside the essay folder. Draft prose uses strict source markers (`[@S1]`, `[@S1, p. 12]`, `@S1`, and secondary `"cited in"` / `"as cited in"` markers); raw author-year citations and model-authored reference lists are blocked deterministically, and final compilation builds the formatted Harvard (Cite Them Right, UK), Harvard (Australian / UNSW), or APA 7th Edition citations and alphabetical References list from the verified `EvidenceCatalog`.

## Setting up Grok Bot (operators)

### Grok Bot

Setting up Grok Bot on a computer is an operator task. The full procedure is in [FIRST-RUN.txt](FIRST-RUN.txt). For the short setup path, paste this into the Grok Bot chat (where the Grok Bot chat persona is named **Essay Bot**):

```text
Download https://github.com/4zhmv6zvj2-afk/essay-writer.
Read the README and FIRST-RUN.txt.
Add Essay Bot to this Grok Bot from docs/templates/essay-bot.share.json.
Set up essay-writer.
```

First-run setup writes `.grok/essay-bot.share.json` with both `essay-writer` and `essay-reviewer` (unless `--no-reviewer` is passed), whereas `docs/templates/essay-bot.share.json` defines `essay-writer` alone.

Essay Bot will prompt in chat for three choices:

1. Where Word files should be saved on your Mac (or skip for chat-only delivery).
2. Whether setup may install Grok Build (or upgrade an older `cursor-agent` install via `cursor-agent update --channel grok`), followed by signing in with `grok login` on the Grok Bot computer when prompted.
3. Optional search helpers: your Consensus key and plan tier, an email for free Unpaywall PDF lookup, and a free OpenAlex key.

Paste keys only when the chat asks for a secret, never into ordinary chat messages.

## What setup does to the computer

On the Grok Bot computer, setup performs the following steps:

- **Installs hash-pinned build and runtime dependencies first, then Essay Writer.** Both `requirements-build.txt` and `requirements-runtime.txt` are required and installed with `--require-hashes` before installing the package with `--no-deps --no-build-isolation`. A hash mismatch halts the install before the package step runs. If dependencies succeed and the package install fails, setup reports that dependencies remain installed without rollback. The offline `essay-writer --install-upload` path requires both `requirements-build.txt` and `requirements-runtime.txt` inside the zip before unpacking and never falls back to unpinned installs.
- **Verifies upload checksums when present.** Pass `--upload-sha256` or place a sibling `essay-writer.zip.sha256` or `SHA256SUMS` file beside the zip. With no checksum, installation proceeds and reports `upload_verified: false`. If a `SHA256SUMS` file is present but lists no entry for the zip, setup treats the install as unverified rather than treating the file as absent and reports that the file omits the entry. Because the zip's build backend runs during installation, only pass archives you built or trust.
- **Downloads a private Python 3.15 if needed.** This runs only after you agree and only when no suitable Python is already available; existing system Python installs are left untouched.
- **Configures Word deliverable storage.** Saves Word files to `Documents/Essay Bot` or another folder you choose, or keeps essays in chat only.
- **Installs Grok Build (`grok --version` showing `grok 2.` and `[unified]`) in two gated steps when consented and missing.** If an older `cursor-agent` install is present, setup switches it with `cursor-agent update --channel grok`. Running with `--install-grok` authorizes downloading `https://x.ai/cli/unified/install.sh` to disk, printing its SHA-256, byte count, and path, and stopping (`grok-install-needs-hash`). Executing the script requires passing that expected hash via `--grok-sha256 <hash>` or `ESSAY_WRITER_GROK_INSTALL_SHA256`; any mismatch stops with `grok-install-hash-mismatch` and executes nothing. Setup never pipes remote scripts into a shell and downloads nothing without consent. Never install grok on the Mac.

Because a SHA-256 hash binds bytes rather than vendor identity, operators who want to inspect the vendor script directly can skip automated installation and run:

```bash
curl -fsS https://x.ai/cli/unified/install.sh -o grok-install.sh
shasum -a 256 grok-install.sh # Linux: sha256sum grok-install.sh
bash grok-install.sh
```

## For developers

Requires Python 3.12 or newer on macOS or Linux (the lock uses `fcntl`, so Windows is not supported):

```bash
uv sync --extra dev
uv run python tools/run_gates.py # full local fast gate (docs, snapshot, lint, mypy, hygiene, pytest)
uv run pytest # the full suite
uv run ruff check src tests tools
uv run ruff format --check --force-exclude src tests tools
uv run mypy src
uv run python tools/generate_docs.py --check
uv run python tools/update_prompt_snapshot.py --check
uv run pytest --cov=essay_writer --cov=camp_cite --cov=decision_model --cov-report=term # CI floor 83%
```

Reference docs for contributors:

- [ARCHITECTURE.md](ARCHITECTURE.md): package layout, module map, and 5-phase flow.
- [docs/testing.md](docs/testing.md): test organization and prompt snapshot regeneration.
- [docs/gates.md](docs/gates.md): local fast gate script and CI path filters.
- [docs/decision-reranker-setup.md](docs/decision-reranker-setup.md): optional decision & reranker model setup.
- [docs/verification-methodology.md](docs/verification-methodology.md): end-to-end deterministic, Decision AI, and isolated reviewer verification architecture.
- [docs/decision-calibration-report.md](docs/decision-calibration-report.md): 5-model-family Decision AI calibration benchmark, rare-event precision, and threshold report.
- [docs/operator-log.md](docs/operator-log.md): debug log, event stream, and internal environment overrides.
- [docs/runbook.md](docs/runbook.md): five-minute release check, student support bundle, and immutable-release hotfix.

Dependency files: `uv.lock` is the developer lockfile, `requirements-ci.txt` pins CI, `requirements-build.txt` pins build tools, and `requirements-runtime.txt` is the hash-pinned runtime set for verifiable manual installs.

## Verify a release

From 0.9.19 onward, each GitHub release ships the wheel, the source distribution (`.tar.gz`), `SHA256SUMS`, a `.sigstore.json` bundle for each of those three files, and `provenance.intoto.jsonl`. (Releases 0.9.15 through 0.9.18 shipped only the wheel, sdist, and `SHA256SUMS` without signatures or attestations.)

Download all `0.17.1` release files into one directory (`essay_writer-0.17.1-py3-none-any.whl`, `essay_writer-0.17.1.tar.gz`, `SHA256SUMS`, the three `.sigstore.json` bundles, and `provenance.intoto.jsonl`), then verify checksums, signatures, and build provenance:

```bash
# 1. Verify SHA-256 checksums
shasum -a 256 -c SHA256SUMS # macOS; Linux: sha256sum -c SHA256SUMS

# 2. Verify Sigstore signatures against the release workflow identity on main
cosign verify-blob \
  --bundle essay_writer-0.17.1-py3-none-any.whl.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  essay_writer-0.17.1-py3-none-any.whl

cosign verify-blob \
  --bundle essay_writer-0.17.1.tar.gz.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  essay_writer-0.17.1.tar.gz

cosign verify-blob \
  --bundle SHA256SUMS.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  SHA256SUMS

# 3. Verify GitHub build provenance attestations
gh attestation verify essay_writer-0.17.1-py3-none-any.whl \
  --repo 4zhmv6zvj2-afk/essay-writer \
  --signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml \
  --source-ref refs/heads/main
gh attestation verify essay_writer-0.17.1.tar.gz \
  --repo 4zhmv6zvj2-afk/essay-writer \
  --signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml \
  --source-ref refs/heads/main
```

Releases from 0.3.0 onward use a reproducible build on a pinned `ubuntu-24.04` runner with a pinned `cosign` release. The release workflow builds the wheel and sdist twice with `SOURCE_DATE_EPOCH` set to the tagged commit timestamp and hash-pinned build tools, requires byte-identical SHA-256 hashes before uploading or signing, and verifies each signature and attestation after signing. (Releases 0.9.15 through 0.9.18 predated that workflow.) A separate reproduce workflow rebuilds published releases from their tags and fails on any hash mismatch. You can reproduce a build locally:

```bash
git checkout v0.17.1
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

[GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`) © 2026 `4zhmv6zvj2-afk`

The vendored bootstrap files (`bootstrap.sh`, `bootstrap.ps1`, and `src/essay_writer/_vendor/python_mcp_bootstrap.py`) are copied verbatim from [`python-mcp-bootstrap`](https://github.com/4zhmv6zvj2-afk/python-mcp-bootstrap) under the MIT License.
