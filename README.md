# Essay Writer

[![OpenSSF Scorecard](https://api.securityscorecards.dev/projects/github.com/4zhmv6zvj2-afk/essay-writer/badge)](https://securityscorecards.dev/viewer/?uri=github.com/4zhmv6zvj2-afk/essay-writer)
[![CI](https://github.com/4zhmv6zvj2-afk/essay-writer/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/4zhmv6zvj2-afk/essay-writer/actions/workflows/ci.yml)
[![OpenSSF Best Practices](https://www.bestpractices.dev/projects/16338/badge)](https://www.bestpractices.dev/projects/16338)
![Python](https://img.shields.io/badge/python-3.12%2B-blue)
![License](https://img.shields.io/badge/license-AGPL--3.0--only-blue)

Essay Writer helps university students research real opened papers, write in their own voice, verify UK Cite Them Right Harvard, Australian Harvard (UNSW), and APA 7th Edition citations and quotes against the opened PDFs, and build a clean Microsoft Word file — all locally on their computer. It also includes **Camp Cite**, a standalone referencing tool for generating, checking, and converting citations across all 3 styles and 17 official-handbook source types.

## Quick Start on Mac

### Antigravity App (Mac, zero-terminal)

If you use **Antigravity App** on macOS, you can install and set up Essay Writer in one step without visiting GitHub Releases, downloading a `.tar.gz` file, opening Terminal, or installing `grok`. Open **Antigravity App** and paste:

```text
Please install and set up Essay Writer from https://github.com/4zhmv6zvj2-afk/essay-writer in Antigravity App on my Mac (follow docs/antigravity-setup.md). Fetch the latest verified release automatically, ask me simple yes/no questions before installing anything or saving folders, keep everything in plain language, and do not ask me to open Terminal or edit config files.
```

For the offline archive fallback or full operator notes (`--attach-antigravity`), see [docs/antigravity-setup.md](docs/antigravity-setup.md). Antigravity App shares `~/.essay-writer/setup.json` and `~/Documents/Essay Bot` with any local Grok Bot install, and you can move an in-progress essay between apps via `essay_project(action="export" | "import")`.

## What you get

- **Real opened papers, checked page-by-page:** Every cited source is read from a real file in your essay folder. Free OpenAlex citation snowballing expands your reading list, descriptive study-quality notes summarize each study's design, and non-blocking public-registry badges (`Crossref`, `OpenAlex`, `Semantic Scholar`) record lookup provenance.
- **Your own natural voice:** Save an optional Voice Profile once and jot a few rough points (by typing or Microsoft Word Dictate) on a 1-page `writing-sheet.docx` so drafting and revision stay in your own words and headings.
- **Honest verification and examiner feedback:** Verification clearly separates the mechanical **File check** (opened PDFs, quotes, page numbers, word band) from the **Claim check** (paraphrased claims checked against opened PDF excerpts). A separate read-only reviewer inspects the finished draft and provides qualitative rubric feedback — never invented numeric marks out of 100 or predicted grades.
- **Clean Microsoft Word output in UK Harvard, Australian Harvard, or APA 7th Edition:** Produces `<module>-final.docx` with deterministic per-essay **Harvard (Cite Them Right, UK, 13th ed.)** ([docs/referencing-harvard.md](docs/referencing-harvard.md)), **Harvard (Australian / UNSW)** ([docs/referencing-harvard-au.md](docs/referencing-harvard-au.md)), or **APA 7th Edition** ([docs/referencing-apa.md](docs/referencing-apa.md)) citations across 17 official-handbook source types (including secondary `"cited in"` / `"as cited in"` citations that list only the opened paper in **References**), anytime pre-compile style switching, zero-LLM mechanical consistency advisories (UK/US spelling, hyphenation, undefined acronyms), citation-safe trim checks, and an optional chat-only AI-Use Declaration kept strictly out of your submission file.
- **Standalone Camp Cite referencing (`camp_cite`):** Generate, check (citation-reference matching, ordering, and style lints), and convert citations and `.docx` reference lists across UK Cite Them Right Harvard (13th ed., `harvard_ctr`), Australian Harvard / UNSW (`harvard_au`), and APA 7th Edition (`apa7`) for all 17 official-handbook source types directly from chat — offline by default (with optional opt-in Crossref/OpenAlex lookup), zero placeholder brackets, explicit coverage reporting, and surgical Word conversion that preserves your original file.
- **Easy revision rounds and tutor feedback:** Completed versions archive automatically. When you edit your Word file or want another pass, roll forward cleanly to Version `N+1` (Stages 1–4, default Stage 4 — Verify and revise). Tutor or supervisor Word margin comments (`word/comments.xml`) are extracted into a revision checklist, and Version 2+ builds automatically create a companion Word Track Changes copy (`<module>-track-changes-v<N-1>-to-v<N>.docx`) while keeping `<module>-final.docx` clean.
- **You stay in charge:** Essay Writer never submits coursework. You approve the plan, review the draft, and own what you submit.

## Using Essay Bot (students)

If Essay Bot is already installed in Antigravity App on your Mac or on Grok Bot, start a new essay right away. Workflow details live in [docs/workflow.md](docs/workflow.md), and shape notes for essays, reports, and reflective diaries live in [docs/academic-writing-helpers.md](docs/academic-writing-helpers.md).

In a session, you move through five clear phases with 3–4 short check-ins:

1. **Phase 1 — Brief & voice (`INGEST_CONTRACT`):** Share your assignment brief, mark scheme, and optional writing voice profile (`essay_intake`). The tool records your question, genre (essay, report, or reflective diary), word band, required headings, and cover rules.
2. **Phase 2 — Verified sources & plan (`EVIDENCE_GRAPH`):** Search academic databases, expand leads with free OpenAlex snowballing, and verify full-text PDFs on disk (`essay_research`). If opened sources genuinely disagree, those disagreements are surfaced before you approve the plan. **Stop 1:** Review and approve your assignment summary and section plan before drafting starts. **Stop 2 (only if needed):** If key papers are paywalled or missing full-text PDFs, you get a short list to fetch from your university library.
3. **Phase 3 — Writing sheet & drafting (`MICRO_SHEET_AND_DRAFTING`):** **Stop 3:** Jot 2–6 quick rough points on your 1-page `writing-sheet.docx` (typing or Microsoft Word Dictate) to anchor your own voice — or explicitly skip it — then draft section by section (`essay_draft`) with unanchored citation notes and citation-safe trim checks when you need to tighten word count.
4. **Phase 4 — Verification, feedback & revision (`VERIFY_AND_REVISE`):** Deterministic checks verify opened PDFs, quotes, word band, student-voice preservation, mechanical consistency, and paraphrased claims against opened excerpts. Then the separate read-only reviewer (`essay_review`) inspects the draft and gives qualitative rubric feedback before sealing a `PASS`. When revising a completed or edited essay, roll forward to Version `N+1` (Stages 1–4, default Stage 4 — Verify and revise) with any Word tutor margin comments turned into a checklist.
5. **Phase 5 — Approval & Word file (`COMPILE`):** **Stop 4:** Read the reviewed draft and approve it (`essay_compile(action="approve_draft")`). Deterministic compilation builds `<module>-final.docx`, `<module>-findings.docx`, `<module>-comments.docx`, and `<module>-provenance.json` (plus a V2+ Track Changes copy when rolling forward, and an optional chat-only AI-Use Declaration kept out of `<module>-final.docx`) — and never submits work.

The finished essay is a Word file (`.docx`) using per-essay **Harvard (Cite Them Right, UK)** ([docs/referencing-harvard.md](docs/referencing-harvard.md)), **Harvard (Australian / UNSW)** ([docs/referencing-harvard-au.md](docs/referencing-harvard-au.md)), or **APA 7th Edition** ([docs/referencing-apa.md](docs/referencing-apa.md)) referencing. Output is Word only.

The chat names the exact folder where the file was written and does not invent a Documents path:

- When a Mac folder was chosen at setup, files copy to `Documents/Essay Bot/<module>/<essay id>/` (or the custom folder you named) via `essay_system(action="copy_to_documents")`.
- When neither folder is available on the machine, the files stay on the active sequence folder under `Essay-writer/<module>/versions/<n>/`.

## Academic integrity

Essay Writer researches and opens sources on disk, captures your own voice anchor via a Micro Writing Sheet or Voice Profile, drafts and checks citations deterministically, and runs an independent read-only review before compiling `.docx`. It can also generate a chat-only AI-Use Declaration for your own records or disclosure form (never inserted into `<module>-final.docx`). The tool does not judge institutional policy and never submits coursework.

- **Student responsibility:** Using a drafting tool without disclosure, or where a course forbids it, is the student's decision and responsibility. The tool does not police usage, and the maintainer does not endorse undeclared submission.
- **Built-in checkpoints:** You approve the assignment summary and section plan before drafting, supply or skip a Micro Writing Sheet, and approve the independently reviewed draft before final Word compilation.
- **Course rules:** If your course prohibits generative assistance, do not use this tool.

## Updating

Ask in chat to check for updates (which runs `essay_system(action="update")` with no Terminal needed), or update from the command line:

```text
essay-writer --check-update
essay-writer --update
```

`--check-update` queries the GitHub Releases API for the newest version and prints your current version, the latest tag, and whether an update is available (falling back to the public releases feed if the API is blocked or rate-limited).

`--update` downloads the release archive, verifies its SHA-256 checksum against `SHA256SUMS` (with opt-in Sigstore verification via `--verify-signature` when `cosign` is on `PATH`; see [Verify a release](#verify-a-release)), installs the hash-pinned runtime and updated package, and runs a health check. If the runtime requirements succeed and a later step fails, the updater reports that the environment changed and was not rolled back. Your essay workspace (`/workspace/Essay-writer` on Grok Bot, or `~/Library/Application Support/EssayWriter` on Mac) and saved setup stay untouched. Start a new chat after updating so the host loads the new server process.

On hosts whose proxy resolves external domains to the standard fake-IP range, set `ESSAY_WRITER_TRUSTED_EGRESS` to a subnet of `198.18.0.0/15` in the environment or setup secrets file. Any invalid token or out-of-range subnet disables the opt-in. Proxies using other ranges such as `10.0.0.0/8` or `100.64.0.0/10` are not supported. Leave this setting empty everywhere else.

If you run from a git checkout, update with `git pull`; `--update` refuses a source checkout unless you pass `--force` to replace it with a release package.

---

## Under the hood (operators, security reviewers, and developers)

- **8-tool single-database MCP surface (7-tool writer server + 1 isolated reviewer server).** Bare `essay-writer` launches the 7-tool stateless writer server (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`) backed by one cloud-sync-safe `sequence.db` file, and `essay-writer --reviewer` launches the isolated `essay_review` server (read-only manuscript inspection with verdict-only writes; `--vnext` and `--vnext --reviewer` remain accepted CLI compatibility aliases).
- **Isolated independent reviewer.** `essay-writer --reviewer` serves one tool, `essay_review`, opening `sequence.db` read-only (`?mode=ro` + `PRAGMA query_only = ON`) during manuscript inspection and writing only sealed verdicts and provenance events via `record_verdict`. The writer server refuses final Word compilation until that separate reviewer seals a `PASS` verdict matching the exact saved draft hash (`ir_sha256`).
- **Durable confirmations with native popups.** Stops 1, 3, and 4, plus roll-forward and archived-module reopen, open native MCP Form Elicitation popups on popup-capable hosts backed by durable `pending_tx` previews in `sequence.db` (and support staged `pending_tx` previews on any host with no time expiry so multi-day pauses or app restarts resume cleanly via `essay_project(action="resume")`; non-elicitation hosts confirm with the student in chat/UI cards first, and if the underlying draft changes, stale confirmations refuse cleanly with `tx-stale`). See [docs/workflow.md](docs/workflow.md) for the full 5-phase workflow.
- **Single-file persistence and read-only legacy safety.** Every new essay writes solely to `sequence.db` (`PRAGMA journal_mode = DELETE`, `PRAGMA synchronous = FULL`, zero lingering `-wal`/`-shm` sidecars in iCloud Drive, OneDrive, or Dropbox) plus ordinary visible essay files (briefs, PDFs, `writing-sheet.docx`, compiled Word outputs). Pre-update older-format folders without `sequence.db` appear as **Previous version (read-only)** and are never altered (`legacy-format-readonly`).
- **Prompt-driven and packaged locally.** Runtime instructions, Antigravity skill rules, and Harvard (UK and Australian) and APA referencing guides live in `src/essay_writer/prompts/`, `src/essay_writer/runtime/`, and `src/camp_cite/` and ship inside the package rather than being fetched at runtime.
- **Published as source.** Students and operators can inspect everything that runs on their computer and verify that any release matches this repository.

## Why this is public

Publishing the source is how the product is distributed. It also lets anyone verify what the agent can touch on a machine, what the confirmation and evidence gates enforce, and how each release artifact was built.

This repository is maintained in the open by one person primarily for bug reports. There is no public feature roadmap or community governance process; see [CONTRIBUTING.md](CONTRIBUTING.md).

## What it is not

- **Not a submission service.** Essay Writer never submits work.
- **Not a hosted service.** There is no central server, user account, or bundled API key; it runs locally as an MCP process.
- **Not a general-purpose Word processor or reference manager.**
- **Not on PyPI.** Releases ship as source archives and verifiable build artifacts on GitHub.

## Citation policy

When the assignment states no source count, cited sources are capped at 12 distinct works per 1,000 words. When the brief states a higher count, that stated count becomes the cap instead of adding to the 12-per-1,000 rate.

Every cited source must be opened from a real file on disk inside the essay folder. Draft prose uses strict source markers (`[@S1]`, `[@S1, p. 12]`, `@S1`, and secondary `"cited in"` markers); raw author-year citations and model-authored reference lists are blocked deterministically, and final compilation builds the formatted Harvard (Cite Them Right, UK), Harvard (Australian / UNSW), or APA 7th Edition citations and alphabetical References list from the verified `EvidenceCatalog`.

## Setting up Grok Bot (operators)

### Grok Bot

Setting up Grok Bot on a computer is an operator task. The full procedure is in [FIRST-RUN.txt](FIRST-RUN.txt). For the short setup path, paste this into the Grok Bot chat:

```text
Download https://github.com/4zhmv6zvj2-afk/essay-writer.
Read the README and FIRST-RUN.txt.
Add Essay Bot to this Grok Bot from docs/templates/essay-bot.share.json.
Set up essay-writer.
```

Essay Bot will prompt in chat for three choices:

1. Where Word files should be saved on your Mac (or skip for chat-only delivery).
2. Whether setup may install Grok Build (or upgrade an older `cursor-agent` install via `cursor-agent update --channel grok`), followed by signing in with `grok login` on the Grok Bot computer when prompted.
3. Optional search helpers: your Consensus key and plan tier, an email for free Unpaywall PDF lookup, and a free OpenAlex key.

Paste keys only when the chat asks for a secret, never into ordinary chat messages.

## What setup does to the computer

On the Grok Bot computer, setup performs the following steps:

- **Installs hash-pinned runtime dependencies first, then Essay Writer.** A hash mismatch halts the install before the package step runs. If dependencies succeed and the package install fails, setup reports that dependencies remain installed without rollback. The offline `essay-writer --install-upload` path requires `requirements-runtime.txt` inside the zip before unpacking and never falls back to unpinned installs.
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
uv run pytest # the full suite
uv run ruff check src tests tools
uv run ruff format --check --force-exclude src tests tools
uv run mypy src
uv run python tools/generate_docs.py --check
uv run python tools/update_prompt_snapshot.py --check
uv run pytest --cov=essay_writer --cov-report=term # CI floor 85%
```

Reference docs for contributors:

- [ARCHITECTURE.md](ARCHITECTURE.md): package layout, module map, and 5-phase flow.
- [docs/testing.md](docs/testing.md): test organization and prompt snapshot regeneration.
- [docs/operator-log.md](docs/operator-log.md): debug log, event stream, and internal environment overrides.
- [docs/runbook.md](docs/runbook.md): five-minute release check, student support bundle, and immutable-release hotfix.
- [docs/writing-type-checklist.md](docs/writing-type-checklist.md): requirements for adding a new writing type.

Dependency files: `uv.lock` is the developer lockfile, `requirements-ci.txt` pins CI, `requirements-build.txt` pins build tools, and `requirements-runtime.txt` is the hash-pinned runtime set for verifiable manual installs.

## Verify a release

From 0.9.19 onward, each GitHub release ships the wheel, the source distribution (`.tar.gz`), `SHA256SUMS`, a `.sigstore.json` bundle for each of those three files, and `provenance.intoto.jsonl`. (Releases 0.9.15 through 0.9.18 shipped only the wheel, sdist, and `SHA256SUMS` without signatures or attestations.)

Download all `0.15.2` release files into one directory (`essay_writer-0.15.2-py3-none-any.whl`, `essay_writer-0.15.2.tar.gz`, `SHA256SUMS`, the three `.sigstore.json` bundles, and `provenance.intoto.jsonl`), then verify checksums, signatures, and build provenance:

```bash
# 1. Verify SHA-256 checksums
shasum -a 256 -c SHA256SUMS # macOS; Linux: sha256sum -c SHA256SUMS

# 2. Verify Sigstore signatures against the release workflow identity on main
cosign verify-blob \
  --bundle essay_writer-0.15.2-py3-none-any.whl.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  essay_writer-0.15.2-py3-none-any.whl

cosign verify-blob \
  --bundle essay_writer-0.15.2.tar.gz.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  essay_writer-0.15.2.tar.gz

cosign verify-blob \
  --bundle SHA256SUMS.sigstore.json \
  --certificate-identity "https://github.com/4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml@refs/heads/main" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com" \
  SHA256SUMS

# 3. Verify GitHub build provenance attestations
gh attestation verify essay_writer-0.15.2-py3-none-any.whl \
  --repo 4zhmv6zvj2-afk/essay-writer \
  --signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml \
  --source-ref refs/heads/main
gh attestation verify essay_writer-0.15.2.tar.gz \
  --repo 4zhmv6zvj2-afk/essay-writer \
  --signer-workflow 4zhmv6zvj2-afk/essay-writer/.github/workflows/release.yml \
  --source-ref refs/heads/main
```

Releases from 0.3.0 onward use a reproducible build on a pinned `ubuntu-24.04` runner with a pinned `cosign` release. The release workflow builds the wheel and sdist twice with `SOURCE_DATE_EPOCH` set to the tagged commit timestamp and hash-pinned build tools, requires byte-identical SHA-256 hashes before uploading or signing, and verifies each signature and attestation after signing. (Releases 0.9.15 through 0.9.18 predated that workflow.) A separate reproduce workflow rebuilds published releases from their tags and fails on any hash mismatch. You can reproduce a build locally:

```bash
git checkout v0.15.2
python -m pip install --require-hashes -r requirements-build.txt
SOURCE_DATE_EPOCH="$(git log -1 --format=%ct)" \
    python tools/reproducible_build.py --outdir dist-rebuild
cd dist-rebuild && shasum -a 256 *.whl *.tar.gz # Linux: sha256sum
```

If those hashes match the release's `SHA256SUMS`, the artifacts are byte-identical to what the tag builds. `tools/reproducible_build.py` normalizes sdist metadata to `SOURCE_DATE_EPOCH` and checks two identical passes; a plain `python -m build` will not match.

The sdist includes the full test suite, fixtures, and prompt snapshot, so `pytest` runs directly from the extracted source archive. The 0.2.1 artifacts predate this setup and are not reproducible; see [HISTORY.md](HISTORY.md).

## Project status

Stable source release maintained for reported bugs. Public history starts with a 0.2.1 import snapshot, and 0.3.0 is the first release built and tagged from commits in this repository; see [HISTORY.md](HISTORY.md). For the threat model and security guarantees, see [SECURITY.md](SECURITY.md#threat-model); for vulnerability reporting, see [SECURITY.md](SECURITY.md).

## License

[GNU Affero General Public License v3.0](LICENSE) (`AGPL-3.0-only`) © 2026 `4zhmv6zvj2-afk`

The vendored bootstrap files (`bootstrap.sh`, `bootstrap.ps1`, and `src/essay_writer/_vendor/python_mcp_bootstrap.py`) are copied verbatim from [`python-mcp-bootstrap`](https://github.com/4zhmv6zvj2-afk/python-mcp-bootstrap) under the MIT License.
