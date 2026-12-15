# Security policy

## Supported versions

| Version | Supported |
| --- | --- |
| 0.12.x | yes |
| < 0.12 | no |

## Reporting

Report vulnerabilities privately through GitHub private vulnerability reporting:

https://github.com/4zhmv6zvj2-afk/essay-writer/security/advisories/new

This keeps the report off the public timeline. We aim to acknowledge reports within 10 business days (14 calendar days), agree on a disclosure schedule with the reporter, and publish an advisory alongside the fix.

If private reporting is unavailable, open a minimal public issue stating only that you have a security report and how to reach you. Never post credentials, tokens, or exploit details in a public issue.

## Threat model

Essay Writer is a local MCP server driven by a host model (Grok Build on a Grok Bot workspace, or Antigravity App on a Mac) that relays the user's words. Because the server only sees tool arguments sent by the host, it cannot prove that a human clicked Confirm or distinguish an attended session from an unattended one. A host model that misbehaves or is steered by untrusted document text can submit a Confirm without human approval.

What the Confirm gate guarantees: on MCP Form Elicitation–capable hosts, Stops 1 (`approve_plan`), 3 (`writing_sheet_skip`), and 4 (`approve_draft`), plus roll-forward and archived-module reopen, open an interactive form popup backed by a durable `pending_tx` record in `sequence.db` whose payload digest is verified on confirmation (`tx-stale` refuses stale confirmations). On non-elicitation hosts (such as Antigravity, where the host skill confirms with the student via its own UI card first), Stops 1, 3, and 4 execute directly unless explicitly staged (`stage_preview=true` / `step="preview"`), while roll-forward on a manually archived module still requires explicit confirmation (`reopen_archived_module=true` or a staged `pending_tx`). `essay_system(action="backups", mode="restore")` always stages a `pending_tx` preview before overwriting `sequence.db`, and `essay_system(action="update", mode="apply", confirm=true)` requires explicit `confirm=true` (it does not use `pending_tx`). Final Word compilation also refuses unless the isolated `essay_review` server (read-only manuscript inspection; verdict-only writes) has sealed a `PASS` verdict matching the exact saved draft hash (`ir_sha256`).

What the Confirm gate does not prevent: non-milestone phase work (ingesting briefs, searching and verifying PDFs, drafting sections, and writing previews) persists working records into `sequence.db` before milestone approval, and on non-elicitation hosts the server cannot prove that the host displayed a UI confirmation card before calling `approve_plan`, `writing_sheet_skip`, `approve_draft`, or `essay_system(action="update", mode="apply", confirm=true)`. `essay_system(action="setup")` previews and binds its stored setup draft via its SHA-256 `digest` (`confirm_ready` / stored draft confirmation), binding the Consensus key, Unpaywall email, and OpenAlex key by SHA-256 hash rather than mere presence.

- **Trusted:** the host model and its chat transport, which are trusted to relay yes/no answers truthfully, keep operator setup notes out of student chat, and invoke tools only with user approval.
- **Untrusted:** remote URLs, redirects, uploaded briefs, downloaded PDFs, inbound Word tutor/supervisor comments, and fetched paper metadata. Prompts fence external text as quoted evidence rather than instructions, which mitigates prompt injection without eliminating risk prior to Confirm. Debug logs, `setup.secrets.json`, and exported debug archives contain local machine data and are treated as sensitive.

Recommendations, in order of value:

- Run sessions attended so the user reads each card before approving a save.
- Use the separate reviewer server (`essay-reviewer`, serving `essay_review`) for independent reviews; it runs in its own process, uses read-only SQLite access (`?mode=ro` + `PRAGMA query_only = ON`) during inspection, writes only sealed verdicts and provenance events on `record_verdict`, and never mutates manuscripts or advances phases.
- Where OS permissions allow, mount the code checkout and read-only inputs read-only for the server account.

## Known limits

These are properties of the current design, listed so they are not mistaken for security boundaries:

- **Published file modes.** New workspace files are published with mode `0644` (`durable.py`), including working files and `sequence.db` holding draft text. `setup.secrets.json` and `incident.jsonl` are created with mode `0600`. On shared machines, other local accounts can read draft text but not secrets.
- **Unsandboxed file-work child.** When Grok Build runs local file-work tasks, the server spawns the CLI under the user's account with a pseudo-terminal and its own session (remote/cloud agents are refused). That child shares the user's filesystem and network permissions while reading untrusted briefs, PDFs, and web pages, so sessions should be run attended.
- **Durable file locations.** On Grok Bot, durable state (setup record, stored keys, and essays) lives under `/workspace`; without a cloud workspace, `essay_system(action="setup")` saves to the explicit path passed to it. On a local Mac using Antigravity App, the shared workspace sits under `~/Library/Application Support/EssayWriter/`, with `~/.essay-writer/setup.json` and `setup.secrets.json` shared with any local Grok Bot install. Word deliverables are written separately to `Documents/Essay Bot/<module>/<essay id>/` (or `Documents/<module>-10/` when `Documents` is mounted without a configured Mac folder).

## Scope

- **No hosted keys or proxies.** Essay Writer is a local MCP server with no bundled keys; keys are read from environment or secret storage and never written to tool results, error messages, or log lines.
- **Gitignore hygiene.** Drafts and generated artifacts (`*.docx`, `output/`, `Essay-writer/*/`, `uploads/*/`) are ignored by git and must never be committed.
- **Staged confirmations and workspace confinement.** Assigned paths are validated before reading or writing. Stops 1, 3, and 4, roll-forward, archived-module reopen, and `essay_system(action="backups", mode="restore")` store staged transactions (`pending_tx`) inside `sequence.db` when staged or on Form Elicitation–capable hosts, `essay_system(action="update", mode="apply", confirm=true)` requires explicit `confirm=true`, and `essay_system(action="setup")` binds its stored preview draft via its SHA-256 `digest` (`confirm_ready`) while hashing the stripped Consensus key, Unpaywall email, and OpenAlex key without echoing secrets. Pre-update folders without `sequence.db` remain read-only (`legacy-format-readonly`).
- **Outbound network filtering (`safe_url`).** All fetches driven by model- or paper-supplied content (paper downloads, research lookups, and dig lookups) route through `safe_url`:
  - Allows `http` and `https` only, with no userinfo and default ports only.
  - Resolves the host and requires every address to be public (blocking loopback, private, link-local, reserved, multicast, unspecified, and IPv6 ULA ranges).
  - Re-validates up to three same-scheme redirects with the same rules.
  - Reads response bodies up to hard per-call caps (25 MiB for papers, 2 MiB for research APIs, 1 MiB for lookups), refusing over-cap responses cleanly as empty/none results without raising exceptions to MCP.
  - Connects directly to the validated IP while preserving the original hostname for TLS SNI and the HTTP `Host` header (including trusted fake-IP addresses), enforcing TLS 1.2+ and preferring hybrid post-quantum key exchange when supported.
  - Only two CLI install fetches bypass `safe_url` and are unreachable from MCP tools: `curl` fetching the fixed Grok Build installer URL (hash-gated before execution) and `pip`/`uv` fetching hash-pinned packages.
- **Trusted proxy opt-in (`ESSAY_WRITER_TRUSTED_EGRESS`).** Accepts comma-separated subnets strictly within `198.18.0.0/15` (for example `198.18.0.0/15` or `198.18.0.1/32`). Any invalid token, supernet such as `198.16.0.0/12`, or private/loopback range disables the entire opt-in. Accepted ranges skip only the public-IP check while keeping every other `safe_url` rule. Set it only on a host whose proxy or DNS is trusted, because the app then connects to that proxy for any host; proxies using `10.0.0.0/8` or `100.64.0.0/10` are unsupported, and you should leave it empty everywhere else.
- **Local Mac Antigravity App plugin (`--attach-antigravity`).** Writes only `plugin.json`, `mcp_config.json` (using resolved absolute local stdio paths and never emitting remote URLs), and `skills/essay-writer/SKILL.md` under `~/.gemini/config/plugins/essay-writer` (loaded on demand only for essay, report, or reflective diary chats, never coding or unrelated chats, rather than applying rules globally, and removing any legacy `rules/AGENTS.md` file on re-attach). It leaves `~/.gemini/config/config.json` and `.grok/config.toml` untouched, points the shared local Mac workspace at `~/Library/Application Support/EssayWriter/`, and never installs `grok` on the Mac.
- **macOS native search-keys dialog (`essay-writer --set-keys`).** Runs only static StandardAdditions `choose from list` and `display dialog` AppleScript templates via fixed `/usr/bin/osascript -` (`shell=False`, no `tell application`, no shell or AppleScript interpolation), uses `with hidden answer` for OpenAlex and Consensus API keys, never echoes entered secrets to stdout, stderr, return payloads, or chat, and writes credentials directly to `setup.secrets.json` with mode `0600`.
- **Portable sequence handoff (`essay_project(action="export" | "import")`, backed by `essay_handoff`).** Exports and imports one sequence bundle between Grok Bot and Antigravity App behind the preview-then-Confirm gate. Import verification fails closed before writing any target files:
  - Refuses symlinks via `lstat` on the archive path itself and refuses any symlink entries inside the zip.
  - Rejects path traversal, dotfiles/hidden paths, setup files (`setup.json`, `setup.secrets.json`), and reserved paths (`versions`, `archived.json`, `last-saved.json`), allowing only `sequence/`, `module/`, `uploads/`, and `kb1/` prefixes.
  - Requires exact format identity and strict integer `format_version` matching (rejecting floats and booleans).
  - Enforces a shared 512 MiB decompressed byte cap across `manifest.json` and payload entries together, plus a 2,000-file cap.
  - Verifies 1:1 manifest-to-archive SHA-256 digests and byte lengths.
  - Stages validated files atomically and preserves existing sequences and differing shared module files (`kept_existing`) instead of overwriting them.
- **Release self-updater (`essay-writer --update`).** Downloads only over HTTPS from `github.com`, `release-assets.githubusercontent.com`, or `objects.githubusercontent.com`, checking `SHA256SUMS` and refusing conflicting or malformed checksum entries. Pass `--verify-signature` (with `cosign` on `PATH`) to also verify `SHA256SUMS.sigstore.json` against the pinned release workflow OIDC identity; manual instructions stay in [README.md](README.md). If requirements succeed and a later step fails, the updater reports that the environment changed without rollback.
- **Debug redaction (`essay-writer --debug-export` and `essay_system(action="support_bundle")`).** Both the CLI debug archive (`essay-writer --debug-export`) and the privacy-scrubbed support bundle (`essay_system(action="support_bundle")` / `essay-writer --support-bundle`) redact `/Users/<name>/...`, `/Volumes/<name>/...`, and `/home/<name>/...` paths (including `/private/` prefixes), emails, stored environment/setup secrets (raw and URL-encoded), `Bearer`/`Proxy-Authorization`/`Cookie`/`Set-Cookie`/`x-api-key`/`api-key`/`mailto` headers and query parameters, and common token patterns (`sk-...`, `xai-...`, `AIza...`, `ghp_...`, `github_pat_...`, `AKIA...`, `xox...`) while leaving variable names such as `CONSENSUS_API_KEY` visible for diagnosis. Rejects symlinked log files and writes `debug.zip` and `support.zip` atomically with mode `0600`. Review debug archives before sharing.
- **Secret file permissions.** Secret files (`setup.secrets.json`, `incident.jsonl`, and exported `debug.zip` / `support.zip` archives) are created directly with mode `0600` before writing content, never written as `0644` and narrowed later.
- **Hash-pinned bootstrap and offline uploads.** `python first_run.py` installs hash-pinned `requirements-runtime.txt` (`--require-hashes`) before installing the package with `--no-deps`, using a byte-identical vendored bootstrap core verified by `VENDOR.json` (see [ARCHITECTURE.md](ARCHITECTURE.md)). Similarly, `essay-writer --install-upload` requires `requirements-runtime.txt` in the zip with no unpinned fallback. Passing `--upload-sha256` or a sibling `<zip>.sha256` / `SHA256SUMS` checks the zip digest and refuses mismatches. If no checksum exists, installation proceeds with `upload_verified: false`; if a `SHA256SUMS` file is present but has no entry for the zip, that is treated not the same as no checksum file, leaving the zip unverified (`upload_verified: false`) and reporting that the checksum file omits the zip. Because the zip's build backend executes during install, pass only trusted archives.
- **Two-step Grok Build installation.** Setup never installs Grok Build silently or pipes remote scripts to a shell. Consent (`--install-grok` or `ESSAY_WRITER_ALLOW_GROK_INSTALL=1`) authorizes downloading `https://x.ai/cli/unified/install.sh` to disk, printing its SHA-256, byte count, and path, and stopping (`grok-install-needs-hash`). Execution requires the expected SHA-256 (`--grok-sha256` or `ESSAY_WRITER_GROK_INSTALL_SHA256`), stopping with `grok-install-hash-mismatch` on mismatch and invoking fixed argv with no shell on match. Because a hash verifies bytes rather than vendor trust, operators preferring manual control can follow the manual command in [FIRST-RUN.txt](FIRST-RUN.txt). Runtime dependencies are pinned in `pyproject.toml` and hash-pinned in `requirements-runtime.txt`.

## Release verification

Releases from 0.3.0 onward use a reproducible build on a pinned `ubuntu-24.04` runner with a pinned `cosign` release. The release workflow builds artifacts twice with `SOURCE_DATE_EPOCH` from the tagged commit, requires identical SHA-256 hashes before uploading or signing, and verifies each Sigstore signature and GitHub attestation before completion. A separate reproduce workflow rebuilds published releases from their tags and fails on any mismatch. See "Verify a release" in [README.md](README.md) for local verification commands.

_This policy covers the software as distributed from this repository._
