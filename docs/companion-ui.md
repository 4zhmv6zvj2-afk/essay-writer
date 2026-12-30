# Companion UI (MCP App)

On MCP App–capable hosts (such as **Antigravity App** and **DeepSeek Harness (`dsh`)**), Essay Writer includes an interactive, 4-tab side-by-side companion workspace synced directly to `sequence.db`. It lets students follow workflow progress, verify cited sources against opened PDFs, fill out their Micro Writing Sheet, and review or edit individual draft sentences without leaving the app or opening Terminal.

- **Side-pane-only entrypoints:** Opens in Split View (`aux_pane`, `hideFloatingComposer: true`) and the full-page sidebar (`global`) via `essay_research`; drafting calls (`essay_draft`) do not emit inline chat iframes.
- **Single self-contained bundle:** Ships as `src/essay_ui/assets/sources.html` with zero external fonts, CDNs, or network fetches.
- **Split module & version picker:** Always shows the essay module selector (`#project-select`) and automatically reveals a version selector (`#version-picker-btn`) whenever a module has more than one version (so archived `V1` and active `V2` stay easy to compare without cluttering single-version essays).
- **Automatic theme sync:** Inherits light and dark mode variables from the host app via `--ui-*` tokens (see [ui-style.md](ui-style.md)).
- **3-language chrome & student-language content:** UI chrome renders in English (`en`), Hong Kong Traditional Chinese (`zh-HK`, also used for Cantonese `yue`), and Simplified Chinese (`zh-CN`), while optional `*_localized` fields let the companion display headings, questions, and summaries in the student's language. In-text citations, full references, and verbatim PDF quotes stay in academic English.

## The four tabs

### 1. Progress & Review

![Progress and Review companion tab](images/ui-progress-review.png)

Shows a 2-view workspace (**Flow graph** and **Timeline**) with guarded 5-second live polling while an essay is active (pausing automatically when completed, read-only, hidden, or editing). **Flow graph** renders the responsive 5-node workflow (**You → Writer → Fact check → Reviewer → Final Word**) with subtle active-edge motion and a clickable ochre revision loop; **Timeline** lists chronological milestones (starting from **Brief saved** and **Essay plan drafted**) with local `HH:MM` timestamps, deterministic file-check counts, optional Decision model checks, review round details with requested changes, and Final Word deliverable readiness.

### 2. Citations & Sources

![Citations and Sources companion tab](images/ui-sources-citations.png)

Lists every saved source in calm hairline-divided rows (accordion on narrow panes, multi-open on wide screens) with segmented **All | Cited | Planned | Unused** filters, a **Copy list** button (with 1.5s `Copied` aria-live feedback), expanded source rows displaying the hanging-indent serif formatted reference directly with **Copy**, drafted sentences paired with the exact source quote and page that backs them, local PDF links verified on disk, and a calm **Verification Proof** popover (bottom sheet on narrow screens) attributing **Reviewer (AI)** and **Decision model** checks separately.

### 3. Writing Sheet

![Writing Sheet companion tab](images/ui-writing-sheet.png)

An interactive in-app companion to the 1-page Microsoft Word Micro Writing Sheet (`writing-sheet.docx`). Shows length-scaled hairline-divided section points (`2`–`6` points), target word counts, section goals, inline source links that jump straight to Tab 2 and expand that source, auto-growing note areas with live word counters, plain-text autosave status (`✓ Saved`, `Saving…`, `Couldn’t save · Retry`), a **Word ⌄** chat-handoff menu, and a sticky footer with **Skip** (confirmation-gated) and **Save & start drafting**.

### 4. Draft

![Draft companion tab](images/ui-draft-studio.png)

A calm serif prose reading view (`17/28`, `max-width: 680px`, with an `Aa` serif/sans toggle inside `⋯`) featuring formatted citations, section navigation (dropdown + Previous/Next), a **Find in draft** search box, a **Flagged** toggle that dims non-flagged sentences without hiding paragraph context, ochre dotted underline flags with merged **Reviewer · Fact check** notes, a scoped **Ask in chat** drawer (`Sentence`, `Paragraph`, or `Section` with untrusted-data fencing), and in-place section editing wired to `essay_ui_draft_save_section` with atomic locked `@S#` citation chips (`[🔒 Author, Year, p. X]`), `⌘/Ctrl+S` save, dirty-confirm `Esc` cancel, optimistic concurrency (`expected_ir_sha256`), and a single blocking citation-guard refusal banner (`Restore citations` · `Ask in chat`).

## Technical reference

- **MCP App resource:** `ui://essay-writer/sources.html` (`text/html;profile=mcp-app`), served only on the writer server (`essay-writer`).
- **App-only tools (`visibility: ["app"]`):** Eight tools. Host-enforced MCP Apps visibility hint asking hosts not to expose these tools to the chat model directly — not server-side authorization over the shared writer stdio connection (a host or model ignoring the hint can invoke `essay_ui_source_set_title_casing`, `essay_ui_source_set_manual_citation`, `essay_ui_writing_sheet` `save`/`autosave`, `essay_ui_draft_edit_sentence`, or `essay_ui_draft_save_section` without a staged Confirm card, while server-side guards still enforce `is_plan_approved()`, archived-version locks, live `UNSUPPORTED_SECTION` manual-citation checks, strict `title_casing` enums, locked `@S#` citation markers, Gate 1 free-edit checks, `expected_ir_sha256` optimistic concurrency, and native OS confirmation on `essay_ui_delete_archived`):
  - `essay_ui_sources_state` — read-only projection for **Progress & Review** and **Citations & Sources** (`engine/ui_sources.py`).
  - `essay_ui_source_set_title_casing` — single-source `title_casing` enum update for the **Citations & Sources** tab, persisted without a staged Confirm card and invalidating in-flight review/compile seals when the value changes (`engine/ui_sources_casing.py:set_source_title_casing`).
  - `essay_ui_source_set_manual_citation` — double-locked manual citation sidecar write for the **Citations & Sources** tab, requiring a live `camp-cite` `UNSUPPORTED_SECTION` refusal in the active style before storing the citation in SQLite `meta` and rotating the manuscript `ir_sha256` (`engine/ui_sources_casing.py:set_source_manual_citation`).
  - `essay_ui_writing_sheet` — `load`, `save`, `autosave`, and confirmation-gated `skip` for the **Writing Sheet** tab (`engine/ui_writing_sheet.py`).
  - `essay_ui_draft_state` — read-only on-demand section loader with search and flagged filters for the **Draft** tab (`engine/ui_draft.py`).
  - `essay_ui_draft_edit_sentence` — backward-compatible single-sentence edit tool preserving locked citation anchors with `expected_ir_sha256` optimistic concurrency (`engine/ui_draft.py`).
  - `essay_ui_draft_save_section` — citation-aware free-edit section save (allowlisted for MCP App hosts and invoked by the bundled `ui/sources/` Draft tab section editor) preserving locked headings and visuals verbatim, enforcing Gate 1 citation/source/quote integrity checks, and writing with `expected_ir_sha256` optimistic concurrency (`engine/ui_draft_free_edit.py`).
  - `essay_ui_delete_archived` — human-only **Move to Trash / Recycle Bin** for archived essays (`engine/ui_delete_archived.py`), gated by an inline confirmation strip, `expected_state_sha256` freshness check, and a server-enforced native OS confirmation popup while keeping Word copies in **Documents** untouched.
- **Security & read-only guarantees:** Read-only views open `sequence.db` via `?mode=ro` + `PRAGMA query_only = ON` and verify local PDF/deliverable URIs against symlinks and size bounds. Interactive writes reject archived versions, reject forged `@S#` citation markers, stage Writing Sheet skips on elicitation-capable hosts, and fence chat handoffs with `BEGIN/END UNTRUSTED SOURCE DATA`. Archived essay removal rejects non-archived or stale essays, requires a native OS confirmation dialog outside the iframe, and moves only the verified archived folder to Trash or the Recycle Bin.
- **Visual design & build commands:** See [ui-style.md](ui-style.md) for `--ui-*` tokens, accessibility rules, and `ui/sources/` build commands.
