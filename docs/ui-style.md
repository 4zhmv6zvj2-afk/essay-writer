# UI style guide

This captures the visual language and conventions used by the existing MCP App companion UI (`ui/sources/`) so every UI surface in this repo looks and behaves like part of the same product.

## Source of truth

- **Design tokens:** [`ui/sources/src/styles.css`](../ui/sources/src/styles.css) lines 1–48 (`:root` and `[data-theme="dark"]`). Do not copy hex palettes into docs or new stylesheets; update the CSS variables in one place so light and dark modes stay in sync.
- **Compiled bundle:** `src/essay_ui/assets/sources.html`, built into a single self-contained HTML file with no external fonts, CDNs, or network fetches by [`ui/sources/build.mjs`](../ui/sources/build.mjs).
- **Adding a second UI:** Extract the `:root` / `[data-theme="dark"]` token block and shared primitives (`.toolbar`, `.tab-btn`, `.btn`, `.pill`, `.notice-bar`, `.empty-state`, `.source-card`) into a shared CSS file rather than duplicating them.

## Theme & semantic colours

All colours go through `--ui-*` tokens, which defer to the host app's MCP App variables (`--color-*`, `--font-sans`) applied via `applyDocumentTheme` and `applyHostStyleVariables` in [`ui/sources/src/main.ts`](../ui/sources/src/main.ts), with built-in light and dark fallbacks.

- **Surfaces:** `--ui-bg-primary` (page & cards), `--ui-bg-secondary` (inputs, toolbars, subtle panels, nested items), `--ui-bg-tertiary` (hover, neutral chips).
- **Text:** `--ui-text-primary` (titles, body copy), `--ui-text-secondary` (labels, metadata, inactive controls), `--ui-text-tertiary` (captions, section kickers, separators).
- **Borders & focus:** `--ui-border-primary` (interactive controls, strong dividers), `--ui-border-secondary` (card outlines, subtle row dividers), `--ui-ring-primary` (keyboard focus & active selection).
- **Status semantics** (always pair `--ui-bg-*`, `--ui-text-*`, and matching `--ui-border-*` where bordered):
  - **Success** (`--ui-*-success`): cited, verified, passed, ok.
  - **Info** (`--ui-*-info`): planned, active tab/filter, selected state, reviewer accent.
  - **Warning** (`--ui-*-warning`): needs review, caution, non-blocking notice.
  - **Danger** (`--ui-*-danger`): retracted, blocker, error notice.
  - **Neutral** (`--ui-bg-tertiary` / `--ui-text-secondary`): unused or inactive.

A few elements in `styles.css` use hardcoded `rgba(...)` values outside the token block (drop shadows, the dotted `.flow-frame` background, and selection halos on `.flow-node-selected` / `.flow-edge-pill-selected`). If you change `--ui-ring-primary` or `--ui-text-info`, update those halos in both light and dark modes too.

## Layout & shell

- **Sticky top toolbar (`.toolbar`):** full-width sticky header with a `1px` bottom border (`--ui-border-secondary`).
  1. Top row (`.toolbar-top`): split module `<select>` (`.select-wrap-module` / `#project-select`) and auto-hiding version `<select>` (`.select-wrap-version` / `#version-select`, hidden when only one version exists) on the left, secondary `Refresh` button on the right.
  2. Tab row (`.tab-row`): underline tabs (`.tab-btn`, `2px` bottom border on `aria-selected="true"`).
  3. Optional filter row (`.filter-row`): wrapping pill toggles (`.filter-pill`, `aria-pressed="true"` for active).
- **Centered content column (`.content`):** `max-width: 1040px` across all tabs (`.toolbar-inner` and `.content` at `1040px`, `.notice-bar` at `min(calc(100% - 36px), 1004px)`) so switching tabs keeps the chrome stationary while the `940px` workflow diagram fits without horizontal scrolling.
- **Spacing:** `12px 18px 10px` toolbar padding, `16px 18px 28px` content padding, `16px–18px` gaps between major cards/sections, `6px–8px` between badges and controls, `10px–14px` inside cards/items.
- **Notices:** place `.notice-bar` between the toolbar and `<main>` using `role="status"` and `aria-live="polite"` (warning tone by default, `data-kind="error"` for danger tone, `data-kind="ok"` for success tone).

## Typography

- **Body:** `--ui-font-sans` (system sans stack), `13.5px` base, `1.55` line-height, antialiased.
- **Scale & hierarchy:**
  - Page/essay title (`.essay-title`): `15.5px`, `600`, tight tracking (`-0.01em`).
  - Card & panel titles (`.card-title`, `.detail-title`): `14.5px`, `600–700`.
  - Body, list items, buttons, tabs: `12.5px–13px`.
  - Metadata & secondary text: `11.5px–12px`.
  - Badges & pills: `10.5px–11px`, `600`, `nowrap`.
  - Section labels (`.section-label`, `.usage-sublabel`): `11px`, uppercase, `600–700`, `0.03em–0.04em` letter-spacing, `--ui-text-tertiary`.
- **Special styles:** use `ui-monospace` only for IDs/codes (`.pill-mono`), and `font-variant-numeric: tabular-nums` for counts.

## Surfaces, depth & shape

- **Flat by default:** define hierarchy with surface tints (`--ui-bg-primary` vs `--ui-bg-secondary`) and `1px solid var(--ui-border-secondary)` borders, not heavy shadows.
- **Shadows only where floating or selected:** `.proof-panel-card` popover, sticky `.draft-drawer` panel, `.flow-node` / `.flow-edge-pill` canvas items, and focus/selection halos.
- **Border radii** (match the tier; prefer the bolded value for new components so styles stay tight):
  - **`999px`**: pills, status badges, filter chips, round pickers, edge pills.
  - **`7px`** (existing range `6px–7px`): buttons, `<select>`, inline citation boxes.
  - **`8px`** (existing range `8px–9px`): notice bars, callouts, nested activity/claim/check rows.
  - **`10px`**: top-level cards (`.source-card`), empty states (`.empty-state`), popovers.
  - **`12px`**: flow canvas frame, flow nodes, detail panels (`.detail-panel`).

## Interaction, accessibility & disclosure

- **Focus rings:** every interactive control uses `outline: 2px solid var(--ui-ring-primary)` on `:focus-visible`.
- **Disabled controls:** `opacity: 0.55–0.7` and `cursor: default`.
- **Progressive disclosure:** keep primary cards scannable; tuck secondary content (full citations, excerpts, raw details) inside `<details class="disclosure">` below a `1px` top border (`.card-disclosures`).
- **ARIA:** use `role="tablist"` / `role="tab"` with `aria-selected`, `aria-pressed` on toggle pills, `.sr-only` labels for icon-only or implicit controls, and `aria-hidden="true"` on decorative SVGs.

## Copy & internationalisation

- Route all user-visible UI text through [`ui/sources/src/i18n.ts`](../ui/sources/src/i18n.ts) with entries for `en`, `zh-HK`, and `zh-CN` (`yue` Cantonese normalises to `zh-HK` UI chrome while optional `*_localized` fields display student-language content).
- Write concise, plain-English labels (for example: `Cited in draft`, `Not reviewed yet`, `From paper`, `Full citation`) rather than internal codes or jargon.

## Build & check commands

When changing anything under `ui/sources/`:

```bash
cd ui/sources && npm run typecheck && npm run build
node ui/sources/build.mjs --check
.venv/bin/python -m pytest tests/test_essay_ui_sources.py tests/test_essay_ui_activity.py tests/test_mcp_ui_sources.py tests/test_ui_writing_sheet.py tests/test_ui_draft.py tests/test_ui_draft_free_edit.py tests/test_ui_delete_archived.py -q
```
