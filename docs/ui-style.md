# UI style guide

This captures the shared **Gallery paper & Prussian ink** visual language and conventions used across the MCP App companion UI (`ui/sources/`) and Essay Writer Desktop so every surface reads like one quiet document with a margin.

## Source of truth

- **Design tokens:** [`ui/sources/src/styles.css`](../ui/sources/src/styles.css) (`:root`, `[data-theme="dark"]`, and `:lang(zh-HK)` / `:lang(zh-CN)` serif font hooks). Do not copy hex palettes into docs or outside token blocks; update the CSS variables in one place so light and dark modes stay in sync.
- **Compiled bundle:** `src/essay_ui/assets/sources.html`, built into a single self-contained HTML file with zero external fonts, CDNs, or network fetches by [`ui/sources/build.mjs`](../ui/sources/build.mjs).
- **Shared primitives:** Keep the `:root` / `[data-theme="dark"]` token block and core primitives (`.toolbar`, `.tab-btn`, `.btn`, `.btn-text`, `.status-dot`, `.flow-stage`, `.timeline-list`, `.attention-item`, `.notice-bar`, `.empty-state`) aligned across surfaces.

## Theme & semantic colours

All colours go through `--ui-*` tokens. The pinned host-overridable tokens defer to MCP App host variables (`--color-background-*`, `--color-text-*`, `--color-border-*`, `--color-ring-primary`, `--font-sans`) applied via `applyDocumentTheme` and `applyHostStyleVariables` in [`ui/sources/src/main.ts`](../ui/sources/src/main.ts), with built-in Gallery paper & Prussian ink light and dark fallbacks. App-owned internal tokens add serif/mono stacks, Prussian ink accent, ochre review flag, citation/selection tints, diff highlights, and popover elevation.

- **Surfaces:** `--ui-bg-primary` (paper canvas), `--ui-bg-secondary` (toolbars, read-only strips, quotes, subtle panels), `--ui-bg-tertiary` (hover, neutral fill).
- **Ink:** `--ui-text-primary` (titles, body copy), `--ui-text-secondary` (labels, metadata, inactive controls), `--ui-text-tertiary` (timestamps, secondary lines, monospace citation keys).
- **Hairlines & focus:** `--ui-border-primary` (interactive controls, strong dividers), `--ui-border-secondary` (row dividers, section hairlines), `--ui-ring-primary` (keyboard `:focus-visible` outline).
- **App-owned internal tokens:**
  - **Typography:** `--ui-font-serif` (local-name lookup only with zero `@font-face` or `url()`), `--ui-font-mono` (citation keys and IDs).
  - **Prussian accent:** `--ui-accent` (solid primary button, active tab underline), `--ui-accent-hover`, `--ui-accent-on`.
  - **Ochre attention (`--ui-flag`, `--ui-flag-bg`):** Reviewer and Decision Model "needs revision" feedback uses a `2px` `--ui-flag` left rule on the normal canvas rather than pink/red alert boxes.
  - **Inline highlights & elevation:** `--ui-cite-bg` (inline citation tint), `--ui-select-bg` (flat selection fill and `1.2s` jump-to-draft flash — replaces all glowing halos and double outlines), `--ui-diff-del-*` / `--ui-diff-ins-*`, and `--ui-shadow-pop` (floating surfaces: popovers, menus, drawers, and toasts).
- **Status semantics (dot + plain text, not rainbow pills):**
  - **Success** (`--ui-*-success`): solid dot (`●`) for verified, cited, facts checked, ready.
  - **Info / Current** (`--ui-*-info`, `--ui-accent`): hollow accent ring (`○`) for current version, drafting, in progress.
  - **Warning / Attention** (`--ui-*-warning`, `--ui-flag`): ochre dot for reviewer changes requested, non-blocking caution.
  - **Danger** (`--ui-*-danger`): reserved strictly for failed verification, failed saves, retracted sources, and destructive actions (`Move to Trash`).
  - **Neutral** (`--ui-border-primary` / `--ui-text-tertiary`): hollow neutral ring for waiting or not started.

## Layout & shell

- **Sticky top chrome (`.toolbar`, `84px` total at narrow):** full-width sticky header with a `1px` bottom border (`--ui-border-secondary`).
  1. Top row (`.toolbar-top`, `44px`): ghost module `<select>` (`#project-select`) on the left, compact ghost version picker button (`#version-picker-btn`, e.g. `V2 Current ⌄`) opening `#version-popover` (listing `Current`, `Submitted`, `Saved version`, plus `↗` chat handoffs `Start new version… ↗` and `Compare versions… ↗` for 2+ versions when the host supports messaging), and a `32px × 32px` spinning icon `Refresh` button (`#refresh-btn`) on the right.
  2. Tab row (`.tab-row`, `40px`): underline tabs (`.tab-btn`) with `2px` `--ui-accent` active underline, showing short labels at `<600px` (`Progress`, `Sources`, `Sheet`, `Draft`) and full labels at `>=600px` (`Progress & review`, `Citations & sources`, `Writing sheet`, `Draft`).
  3. Optional filter row (`.filter-row`): shown on the Sources tab only.
- **Read-only strip (`.readonly-strip`, `36px`, `--ui-bg-secondary`):** shown directly below the toolbar whenever viewing a non-current or read-only version (`Viewing V1 — Submitted, read-only` or `Viewing V1 — Saved version, read-only`), with `Continue from V1 ↗` (when messaging is available) and `Move to Trash` (for eligible archived versions).
- **Centered content column (`.content`):** `max-width: 1040px` across all tabs (`.toolbar-inner` and `.content` at `1040px`, `.notice-bar` at `min(calc(100% - 36px), 1004px)`). Pane horizontal padding scales `16px` (`<600px`) → `24px` (`>=600px`) → `32px` (`>=900px`).
- **Tab 1 Progress & review layout:**
  - Essay title, 2-line clamped brief (`More`/`Less` toggle), and referencing style appear **once** on Tab 1 and are not repeated on Tabs 2–4.
  - A segmented **Flow graph | Timeline** view switcher (`.progress-view-bar`) sits at the top of Tab 1 alongside a subtle hollow Prussian dot + `Live` indicator shown only while active 5-second background polling is running (hidden when completed, read-only, or idle).
  - **Flow graph (default):** Responsive 5-node workflow stage (`.flow-stage`: You → Writer → Fact check → Reviewer → Final Word) using native `<button>` nodes over decorative `<svg aria-hidden="true">` connectors. Wide (`>=720px`) renders horizontally with a curved ochre (`--ui-flag`) return loop beneath `Reviewer → Writer`; narrow (`<720px`) stacks vertically with a right-side return lane. Active-edge dashed motion (`@keyframes flowDash`) opts in strictly under `@media (prefers-reduced-motion: no-preference)` and stops when completed or read-only.
  - **Timeline:** Chronological milestone strip (`.timeline-list`) with local tabular `HH:MM` clock timestamps (`Today, HH:MM` / `DD Mon, HH:MM`), role tags, and status dots; stacks above `.detail-panel` at `<900px` and switches to a two-column sticky rail (`320px` left, `minmax(0, 1fr)` detail right) at `>=900px`.
  - Calm reviewer detail uses `2px` `--ui-flag` left-rule `.attention-item` blocks with `Show in draft →` (switches to Tab 4, scrolls to the matched sentence, and flashes `--ui-select-bg` for `1.2s`), plain Reviewer summary, collapsed-by-default `Claim-by-claim check` disclosure, and a Final Word status row.
- **Notices & toasts:** place `.notice-bar` between the toolbar/read-only strip and `<main>` using `role="status"` and `aria-live="polite"` (warning tone by default, `data-kind="error"` for danger, `data-kind="ok"` for success). Quiet ephemeral feedback (`Sent to chat`) uses `#toast`.

## Typography

- **Body:** `--ui-font-sans` (system sans stack), `14px` base, `1.43` line-height, antialiased. Weights **400 / 500 / 600 only** (no `700`).
- **Scale & hierarchy:**
  - Essay title (`.essay-title`): `20px / 28px`, `600`, tight tracking (`-0.01em`).
  - Draft prose (`.draft-para-prose`) and review quotes (`.attention-quote`): `--ui-font-serif`; `.draft-para-prose` is `17px / 28px` and `.attention-quote` is `15px`.
  - Section & panel titles: `.detail-title` is `15px`, `600`; `.card-title` is `14.5px`, `600`.
  - Section labels (`.section-label`, `.usage-sublabel`): `13px`, `500`, sentence case, `--ui-text-secondary` (no uppercase headers).
  - Metadata & secondary lines: `13px`, `--ui-text-tertiary` (separate inline tokens with CSS gap, commas, or em dashes rather than `U+00B7` middle dots).
- **Special styles:** use `--ui-font-mono` only for citation keys and IDs (`.cite-key-mono`, `.pill-mono`), and `font-variant-numeric: tabular-nums` for counts and dates.

## Surfaces, depth & shape

- **Flat by default:** define hierarchy with hairline dividers (`1px solid var(--ui-border-secondary)`), whitespace, and subtle surface shifts (`--ui-bg-primary` vs `--ui-bg-secondary`), never cards inside cards and never glowing outlines.
- **Elevation only where floating:** `#version-popover`, `.proof-panel-card`, `.draft-ask-drawer`, `.ws-word-menu`, `.draft-more-menu`, and `#toast` use `--ui-shadow-pop`.
- **Border radii:** `4px` for inline citation tints and compact tags; `6px` for buttons, inputs, segmented controls, and notices; `8px` for popovers, drawers, and toasts.

## Interaction, accessibility & motion

- **Focus rings:** every interactive control uses `outline: 2px solid var(--ui-ring-primary); outline-offset: 2px;` on `:focus-visible` only (no box-shadow rings); `.tab-btn:focus-visible` uses `outline-offset: -2px`.
- **Motion:** `120ms ease-out` transitions for popovers and hover states, a single `400ms` spin on refresh, a `1.2s` `--ui-select-bg` flash on jump-to-draft, and subtle active-edge dash flow (`@keyframes flowDash`, `1.8s linear infinite`) opted in via `@media (prefers-reduced-motion: no-preference)`. All transitions and animations collapse under `@media (prefers-reduced-motion: reduce)`.
- **ARIA:** `role="tablist"` / `role="tab"` with roving `tabindex` and arrow-key navigation, `role="menu"` / `role="menuitemradio"` / `role="menuitem"` with arrow-key navigation and `Escape` focus restoration in the version picker, `aria-live="polite"` on notices, toasts, and `#sr-live`, and `aria-hidden="true"` on decorative SVGs and dots.

## Copy & internationalisation

- Route all user-visible UI text through [`ui/sources/src/i18n.ts`](../ui/sources/src/i18n.ts) with entries for `en`, `zh-HK`, and `zh-CN`, synced against the cross-surface glossary in [`contracts/i18n-shared.json`](../contracts/i18n-shared.json).
- Use the shared version vocabulary (`Current`, `Submitted`, `Saved version`, `Continue from {v}`, `Start fresh`, `Compare versions`) and plain-English step names (`Fact check`, `Reviewer`, `Final Word`).

## Build & check commands

When changing anything under `ui/sources/`:

```bash
cd ui/sources && npm run typecheck && npm run build && node build.mjs --check
.venv/bin/python -m pytest tests/test_essay_ui_sources.py tests/test_essay_ui_activity.py tests/test_mcp_ui_sources.py tests/test_ui_writing_sheet.py tests/test_ui_draft.py tests/test_ui_draft_free_edit.py tests/test_ui_delete_archived.py -q
```
