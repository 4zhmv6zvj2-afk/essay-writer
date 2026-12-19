# Essay Writer verification map

This directory is the source for verifying Essay Writer the way a student uses it. Read this index, then use the matching feature file.

The surface is the 7-tool writer MCP server (`essay_project`, `essay_intake`, `essay_research`, `essay_draft`, `essay_compile`, `essay_system`, and standalone `camp_cite`). The command is `essay-writer` with no arguments (`placeholders/mcp.config.json`). The Build shell mounts those handlers. The reviewer is a second process, `essay-writer --reviewer`, and it only adds `essay_review`.

## Baseline preconditions

- Launch with `.cursor/skills/verify-essay-writer/scripts/verify-essay-writer launch` so the student folder starts empty.
- `ESSAY_WRITER_ROOT` is that student folder and sits outside the checkout.
- `essay_system(action="setup")` has created `Essay-writer/`, `uploads/`, and `loose/` there.
- Doctor reports the installed package version, `alive` true, `app_path` equal to that folder, and all 7 writer tools mounted (without `essay_review`).
- Do not drive a server that this run did not start. Do not point `ESSAY_WRITER_ROOT` at the checkout or at another live essay folder.

## Driving conventions

- Start every recipe from the launched student folder unless the feature names other state.
- Use the helper script for `launch`, `check-setup`, `scan-public`, and `cleanup`. Drive feature flows directly through the 7 live writer MCP tools (and `essay_review` on `--reviewer`).
- Resolve student checkpoints (Stops 1, 3, and 4) via native Form Elicitation popups or `essay_draft(action="confirm_action", tx_id=...)` when staged.
- Treat module ids as the codes the product already documents, such as `MOD1004AA`. A sequence id looks like `MOD1004AA-1`.
- Leave catalog and optional neural-provider keys (including `CONSENSUS_API_KEY`, `OPENALEX_API_KEY`, `ESSAY_WRITER_UNPAYWALL_EMAIL`, `GEMINI_API_KEY`, `OPENROUTER_API_KEY`, and `TYPESAFE_API_KEY`) in the environment. Do not pass them as door arguments and do not print them.
- Keep proof files in `/tmp/essay-verify-evidence/`. Cleanup removes the run directory this script created and leaves that evidence directory.

## Proof and skip reporting

- Record the tool call and the file or `sequence.db` row it wrote, not only the final sentence.
- A gather proof includes the saved evidence records in `sequence.db` (and any `search-results.json` card written under the sequence folder) plus the distinct work count (title, author, year).
- A Word proof includes the compiled `.docx` path, its `<module>-provenance.json`, and the sealed review verdict in `sequence.db`.
- Say which feature file and which entry you drove.
- An entry you did not drive is not verified. Say the command you would have run and the precondition that was missing.

## Feature entry contract

Each feature file has an H1, one opening paragraph, and these H2 sections in order.

1. `Sub-features`
2. `How to get to it (user POV)`
3. `Driving it with verify-essay-writer`
4. `Gotchas`

## Features

- [Research gather and citation list](./research-gather.md) covers the assignment brief, `essay_project(action="create")`, `essay_intake`, `essay_research(action="search")`, and verified sources in `sequence.db`.
- [First-draft review](./first-draft-word.md) *(legacy filename retained for test compatibility)* covers section drafting (`essay_draft`) and isolated independent review (`essay_review`, requiring matching `ir_sha256` on `record_verdict`).
- [Final compiled Word](./stage-10-word.md) *(legacy filename retained for test compatibility)* covers Stop 4 approval (`essay_compile(action="approve_draft")`), deterministic Word compilation (`essay_compile(action="compile", copy_to_documents=true)`), and V2+ Track Changes comparisons.
