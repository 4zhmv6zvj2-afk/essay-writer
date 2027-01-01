# Coding standards (review-time judgement checks)

Deterministic rules (formatting, imports, types, import-graph cycles, refusal `next` text, repo hygiene, pin ceiling, ReDoS/weak-hash checks) are enforced by `tools/run_gates.py` and `pytest -m contract`. This file covers **judgement calls** for code review.

## 1. Joint-state interactions

When a change clears, migrates, or updates one persisted record class (such as `sequence.db` via `store/sequence_db.py`, `setup.secrets.json` via `workspace/setup_store.py`, `.decision-audit-cache.json`, or `pdf-read-gaps.json`), check that a sibling active record on the same file or key survives intact. Require a test exercising both records simultaneously rather than each in isolation.

## 2. Negative-context prose guards

When broadening a parser, matcher, or regex for a new phrasing (cover-page fields, bullet prefixes, British/US variants, author-year markers, or format cues), verify that unrelated prose outside the target section does not trigger it. Every broadened matcher needs at least one negative test carrying the new keyword in non-matching prose.

## 3. Single-owner consolidation and move/delete completeness

When a change consolidates ownership of a file format, lookup table, or domain invariant into one module (such as `workspace/state.py`, `citations/camp_cite_adapter.py`, or `research/sources.py`), or moves, replaces, or removes the last caller of a symbol (including moved helpers, temporary re-export aliases, `_REEXPORTED_*` silencers, constants, or test helpers in `tests/helpers.py`), delete the old definition in the same change and grep across `src/`, `tests/`, and `tools/` for any shadow copies or remaining references before finishing.

## 4. Observable-artifact assertions and non-tautological tests

Prefer asserting on tool replies, persisted JSON/Markdown files, or `.docx` XML over inspecting private helper names or source strings (see `docs/testing.md#contract-pins`). Every test must be able to fail: never write vacuous loops/conditionals, dead `if` guards, or redundant `or` branches that let a broken implementation pass silently (static checks enforced by `tools/check_tautological_tests.py`).

## 5. Minimal comments (fix code first; comment only as a last resort)

If a piece of code feels like it needs a comment, fix the code first: rename symbols, extract a small helper, encode the invariant in a type or constant, move cross-cutting rules into docs, and lock the behaviour down with a test. Write a `#` comment only when there is genuinely no other way around it — targeted tool directives (`# noqa: <CODE>`, `# type: ignore[<code>]`, `# pragma: no cover`) or an external constraint outside our control (an upstream API quirk, OS edge case, regex ReDoS limit, or counterintuitive external specification rule) that even clear code cannot convey on its own. Blanket `# type: ignore` and `# noqa` suppressions are banned (enforced by Ruff `PGH003`/`PGH004`): rare suppression directives must name the specific rule or error code and state why the check cannot be satisfied directly. Avoid section banners (`# --- ... ---`) and "what" narration, and prune redundant comments opportunistically when touching an existing file.

## 6. Feature-aligned tests and shared builders

Keep one topic per small module with a matching test file: extract shared checks first, split oversized modules by natural topic before adding features, and never create catch-all files. Add new tests to the feature's existing test module rather than creating chronological PR, wave, polish, or fix bucket files (`test_pr*`, `test_wave*`, `*_polish.py`, `*_fixes.py`). Reuse shared builders in `tests/helpers.py` (`setup_workspace`, `write_standard_pdf`, `json_url_response`) instead of copy-pasting local workspace, PDF, or URL stub helpers across test files.

## 7. Keep large modules and functions from growing (Boy Scout Rule)

New non-excluded `src/` Python files stay at `<= 450` non-blank lines (comments count toward the limit) (`tools/check_file_sizes.py`), and new code stays at cyclomatic complexity `<= 20`, statement count `<= 80`, and `0` nested ternaries (legacy counts pinned in `LEGACY_NESTED_TERNARIES`) (`tools/check_complexity.py`). Existing oversized files and functions are pinned in strict downward-only ratchets; when modifying one, extract the piece you touch into a focused helper or sibling module rather than rewriting untouched working code purely to shrink counts. Never strip blank lines, compress statements, drop type annotations, or golf names or expressions purely to clear a file-size, LOC, complexity, or statement cap; extract a cohesive helper or module, or ask for explicit maintainer approval instead. For a rare new file that genuinely belongs above 450 non-blank lines as a single cohesive unit (such as a flat translation/data table or tightly coupled engine where splitting hurts readability), stop and ask for explicit maintainer approval before exceeding the cap or adding an exemption rather than forcing an awkward split.

## 8. Compartment border ratchets

`tools/check_compartments.py` enforces the default-deny compartment import matrix, 3-way host plugin quarantine, narrow external `install(core)` seam, dynamic-import ban, JS/TS location lock, and shared UI host-neutrality. Allowed edges and seams may shrink as code decouples, and must never widen silently without explicit approval and justification in review.

## 9. Shared cross-platform contracts

Core `contracts/` (`contracts/openrouter-policy.json`, `contracts/i18n-shared.json`, `contracts/security-vectors.json`, `contracts/camp-cite-schema.json`, `contracts/client-responses.json`, and `contracts/refusals.json`) is the sole editable source of truth for cross-client contracts—shared policy, endpoints, defaults, localization rules, golden security test vectors, Camp Cite client form schemas, client-facing MCP response contracts, and localized MCP wire refusal catalogs. Downstream clients sync or generate from Core rather than hand-editing duplicates; any new or changed client-facing MCP action or wire refusal code must update `contracts/client-responses.json` or `contracts/refusals.json` and pass `tools/check_client_contracts.py` alongside `pytest -m contract`.
