import { sanitizeUiText } from "./draft";
import {
  type UiLang,
  fmtWsMetaSummary,
  fmtWsNoteAria,
  fmtWsSavedAgo,
  fmtWsTargetWords,
  fmtWsWordCount,
  localizeKnownText,
  normalizeUiLang,
  t,
} from "./i18n";

export type WritingSheetStatus = "pending" | "imported" | "skipped";
export type SaveStatusState =
  | "idle"
  | "saving"
  | "saved_fresh"
  | "saved_relaxed"
  | "unsaved"
  | "skipped"
  | "failed"
  | "readonly";

export interface WritingSheetSourceRef {
  source_id: string;
  short_citation: string;
  title: string;
  page: string | null;
  excerpt: string;
  summary: string;
}

export interface WritingSheetPoint {
  section_id: string;
  heading: string;
  heading_subtitle: string;
  target_words: number;
  goal: string;
  guide_paragraph: string;
  guide_is_fallback: boolean;
  sources: WritingSheetSourceRef[];
  note_text: string;
  word_count: number;
}

export interface WritingSheetViewPayload {
  schema_version: number;
  ui_language: UiLang;
  active_essay_id: string | null;
  essay_title: string;
  phase: string;
  read_only: boolean;
  plan_approved: boolean;
  can_edit: boolean;
  writing_sheet_status: WritingSheetStatus;
  recommended_points: number | null;
  target_words: number | null;
  has_draft: boolean;
  saved_note_count: number;
  total_note_words: number;
  points: WritingSheetPoint[];
  empty_reason: string | null;
}

const WORD_TOKEN_RE =
  /[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]|[A-Za-z0-9]+(?:['\u2019\-][A-Za-z0-9]+)*/g;
const CITATION_TAG_RE = /\[@S\d+[^\]]*\]|\(@S\d+[^)]*\)|（@S\d+[^）]*）/gi;
const SIMILARITY_TOKEN_RE = /[\u4e00-\u9fff\u3400-\u4dbf\uf900-\ufaff]|[a-z0-9]+/g;
const MIN_SIMILARITY_TOKENS = 12;
const SIMILARITY_SHINGLE_SIZE = 3;
const SIMILARITY_OVERLAP_THRESHOLD = 0.7;

function tokenizeForSimilarity(text: string): string[] {
  if (!text) {
    return [];
  }
  const stripped = text.replace(CITATION_TAG_RE, " ").toLowerCase();
  return stripped.match(SIMILARITY_TOKEN_RE) ?? [];
}

export function isNearlyIdenticalToGuide(noteText: string, guideText: string): boolean {
  const noteTokens = tokenizeForSimilarity(noteText);
  const guideTokens = tokenizeForSimilarity(guideText);
  if (noteTokens.length < MIN_SIMILARITY_TOKENS || guideTokens.length < MIN_SIMILARITY_TOKENS) {
    return false;
  }
  const guideShingles = new Set<string>();
  for (let i = 0; i <= guideTokens.length - SIMILARITY_SHINGLE_SIZE; i += 1) {
    guideShingles.add(`${guideTokens[i]} ${guideTokens[i + 1]} ${guideTokens[i + 2]}`);
  }
  const totalNoteShingles = noteTokens.length - SIMILARITY_SHINGLE_SIZE + 1;
  let matches = 0;
  for (let i = 0; i < totalNoteShingles; i += 1) {
    if (guideShingles.has(`${noteTokens[i]} ${noteTokens[i + 1]} ${noteTokens[i + 2]}`)) {
      matches += 1;
    }
  }
  return matches / totalNoteShingles >= SIMILARITY_OVERLAP_THRESHOLD;
}

function isObj(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function strVal(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function optStr(value: unknown): string | null {
  return typeof value === "string" && value.length > 0 ? value : null;
}

function optPosInt(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? Math.round(value)
    : null;
}

function nonNegInt(value: unknown): number {
  return typeof value === "number" && Number.isFinite(value) && value >= 0
    ? Math.round(value)
    : 0;
}

function wsEl<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text !== undefined) {
    node.textContent = text;
  }
  return node;
}

function countNoteWords(text: string): number {
  if (!text) {
    return 0;
  }
  const matches = text.match(WORD_TOKEN_RE);
  return matches ? matches.length : 0;
}

function autoResizeTextarea(ta: HTMLTextAreaElement): void {
  if (!ta.style) {
    return;
  }
  ta.style.height = "auto";
  if (typeof ta.scrollHeight === "number" && ta.scrollHeight > 0) {
    ta.style.height = `${Math.max(96, ta.scrollHeight)}px`;
  }
}

export function parseWritingSheetPayload(raw: unknown): WritingSheetViewPayload | null {
  let candidate: unknown = raw;
  if (isObj(raw) && !Array.isArray(raw.points) && isObj(raw.data)) {
    if (raw.ok === false) {
      return null;
    }
    candidate = raw.data;
  }
  if (!isObj(candidate) || !Array.isArray(candidate.points)) {
    return null;
  }

  const points: WritingSheetPoint[] = [];
  for (const rawPt of candidate.points) {
    if (!isObj(rawPt)) {
      continue;
    }
    const sectionId = strVal(rawPt.section_id).trim();
    if (!sectionId) {
      continue;
    }
    const rawSources = Array.isArray(rawPt.sources) ? rawPt.sources : [];
    const sources: WritingSheetSourceRef[] = [];
    for (const rawSrc of rawSources) {
      if (!isObj(rawSrc)) {
        continue;
      }
      const sid = strVal(rawSrc.source_id).trim();
      if (!sid) {
        continue;
      }
      sources.push({
        source_id: sid,
        short_citation: sanitizeUiText(strVal(rawSrc.short_citation, sid)),
        title: sanitizeUiText(strVal(rawSrc.title)),
        page: optStr(sanitizeUiText(strVal(rawSrc.page))),
        excerpt: sanitizeUiText(strVal(rawSrc.excerpt), { multiline: true }),
        summary: sanitizeUiText(strVal(rawSrc.summary), { multiline: true }),
      });
    }
    const noteText = sanitizeUiText(strVal(rawPt.note_text), { multiline: true });
    const heading = sanitizeUiText(strVal(rawPt.heading, sectionId));
    const rawSub = sanitizeUiText(strVal(rawPt.heading_subtitle)).trim();
    points.push({
      section_id: sectionId,
      heading,
      heading_subtitle: rawSub && rawSub !== heading ? rawSub : "",
      target_words: nonNegInt(rawPt.target_words),
      goal: sanitizeUiText(strVal(rawPt.goal), { multiline: true }),
      guide_paragraph: sanitizeUiText(strVal(rawPt.guide_paragraph), { multiline: true }),
      guide_is_fallback: Boolean(rawPt.guide_is_fallback),
      sources,
      note_text: noteText,
      word_count:
        typeof rawPt.word_count === "number" && Number.isFinite(rawPt.word_count)
          ? Math.max(0, Math.round(rawPt.word_count))
          : countNoteWords(noteText),
    });
  }

  const rawStatus = strVal(candidate.writing_sheet_status);
  const status: WritingSheetStatus =
    rawStatus === "imported" || rawStatus === "skipped" ? rawStatus : "pending";

  return {
    schema_version: nonNegInt(candidate.schema_version) || 1,
    ui_language: normalizeUiLang(candidate.ui_language),
    active_essay_id: optStr(candidate.active_essay_id),
    essay_title: sanitizeUiText(strVal(candidate.essay_title)),
    phase: strVal(candidate.phase),
    read_only: Boolean(candidate.read_only),
    plan_approved: Boolean(candidate.plan_approved),
    can_edit: Boolean(candidate.can_edit),
    writing_sheet_status: status,
    recommended_points: optPosInt(candidate.recommended_points),
    target_words: optPosInt(candidate.target_words),
    has_draft: Boolean(candidate.has_draft),
    saved_note_count: nonNegInt(candidate.saved_note_count),
    total_note_words: nonNegInt(candidate.total_note_words),
    points,
    empty_reason: optStr(sanitizeUiText(strVal(candidate.empty_reason))),
  };
}

export interface WritingSheetRenderCallbacks {
  lang: UiLang;
  payload: WritingSheetViewPayload | null;
  draftNotes: Map<string, string>;
  saveState: SaveStatusState;
  savedAtMs: number | null;
  isLoading: boolean;
  isBusy: boolean;
  canSendMessage: boolean;
  skipConfirmOpen: boolean;
  wordMenuOpen: boolean;
  createChevron: () => SVGSVGElement;
  onNoteInput: (sectionId: string, text: string, wordCount: number) => void;
  onRetrySave: () => void;
  onJumpToSource: (sourceId: string) => void;
  onToggleWordMenu: (open: boolean) => void;
  onWordAction: (action: "open" | "import") => void;
  onToggleSkipConfirm: (open: boolean) => void;
  onConfirmSkip: () => void;
  onSaveAndDraft: () => void;
}

export function applyStatusText(
  statusEl: HTMLElement | null,
  lang: UiLang,
  state: SaveStatusState,
  payload: WritingSheetViewPayload | null,
  savedAtMs: number | null,
  onRetry: () => void,
): void {
  if (!statusEl || !payload) {
    return;
  }
  statusEl.textContent = "";
  statusEl.className = "ws-status-text";

  if (payload.read_only || state === "readonly") {
    statusEl.hidden = false;
    statusEl.textContent = t(lang, "ws.statusReadOnly");
    return;
  }
  if (state === "saving" || state === "unsaved") {
    statusEl.hidden = false;
    statusEl.textContent = t(lang, "ws.statusSaving");
    return;
  }
  if (state === "failed") {
    statusEl.hidden = false;
    statusEl.classList.add("ws-status-danger");
    statusEl.appendChild(document.createTextNode(`${t(lang, "ws.statusCouldntSave")} — `));
    const retryBtn = wsEl("button", "btn-text ws-retry-btn", t(lang, "ws.retry"));
    retryBtn.type = "button";
    retryBtn.addEventListener("click", () => onRetry());
    statusEl.appendChild(retryBtn);
    return;
  }
  if (state === "saved_fresh") {
    statusEl.hidden = false;
    statusEl.textContent = `✓ ${t(lang, "ws.statusSaved")}`;
    return;
  }
  if (state === "saved_relaxed") {
    statusEl.hidden = false;
    const mins =
      savedAtMs !== null ? Math.max(0, Math.floor((Date.now() - savedAtMs) / 60_000)) : 0;
    statusEl.textContent = fmtWsSavedAgo(lang, mins);
    return;
  }
  if (state === "skipped" || payload.writing_sheet_status === "skipped") {
    statusEl.hidden = false;
    statusEl.textContent = t(lang, "ws.statusSkipped");
    return;
  }
  if (payload.writing_sheet_status === "imported") {
    statusEl.hidden = false;
    statusEl.textContent = `✓ ${t(lang, "ws.statusSaved")}`;
    return;
  }
  statusEl.hidden = true;
}

export function renderWritingSheetTab(opts: WritingSheetRenderCallbacks): {
  root: HTMLElement;
  statusEl: HTMLElement | null;
} {
  const {
    lang,
    payload,
    draftNotes,
    saveState,
    savedAtMs,
    isLoading,
    isBusy,
    canSendMessage,
    skipConfirmOpen,
    wordMenuOpen,
  } = opts;
  const wrap = wsEl("div", "ws-shell");

  if (!payload) {
    wrap.appendChild(
      wsEl(
        "div",
        "empty-state",
        isLoading ? t(lang, "ws.loading") : t(lang, "ws.waiting"),
      ),
    );
    return { root: wrap, statusEl: null };
  }

  if (!payload.plan_approved || payload.points.length === 0) {
    const message = payload.empty_reason
      ? localizeKnownText(lang, sanitizeUiText(payload.empty_reason))
      : !payload.plan_approved
        ? t(lang, "ws.beforePlan")
        : t(lang, "ws.noPoints");
    wrap.appendChild(wsEl("div", "empty-state", message));
    return { root: wrap, statusEl: null };
  }

  const metaBar = wsEl("div", "ws-meta-bar");
  metaBar.appendChild(
    wsEl(
      "div",
      "ws-meta-summary",
      fmtWsMetaSummary(lang, payload.points.length, payload.target_words),
    ),
  );

  const metaRight = wsEl("div", "ws-meta-right");
  const statusEl = wsEl("span", "ws-status-text");
  statusEl.id = "ws-status-text";
  statusEl.setAttribute("role", "status");
  statusEl.setAttribute("aria-live", "polite");
  applyStatusText(statusEl, lang, saveState, payload, savedAtMs, opts.onRetrySave);
  metaRight.appendChild(statusEl);

  if (!payload.read_only && payload.can_edit && canSendMessage) {
    const wordWrap = wsEl("div", "ws-word-wrap");
    const wordBtn = wsEl("button", "ws-word-btn");
    wordBtn.type = "button";
    wordBtn.dataset.focusKey = "ws-word-btn";
    wordBtn.setAttribute("aria-haspopup", "menu");
    wordBtn.setAttribute("aria-expanded", String(wordMenuOpen));
    wordBtn.setAttribute("aria-controls", "ws-word-menu");
    wordBtn.disabled = isBusy;
    wordBtn.appendChild(document.createTextNode(t(lang, "ws.wordMenu")));
    wordBtn.appendChild(opts.createChevron());
    wordBtn.addEventListener("click", (event) => {
      event.stopPropagation();
      opts.onToggleWordMenu(!wordMenuOpen);
    });
    wordWrap.appendChild(wordBtn);

    const menu = wsEl("div", "ws-word-menu");
    menu.id = "ws-word-menu";
    menu.setAttribute("role", "menu");
    menu.hidden = !wordMenuOpen;

    const addMenuItem = (
      action: "open" | "import",
      dataAction: string,
      labelKey: string,
    ): void => {
      const item = wsEl("button", "version-menu-item version-menu-action");
      item.type = "button";
      item.setAttribute("role", "menuitem");
      item.dataset.action = dataAction;
      item.appendChild(wsEl("span", undefined, t(lang, labelKey)));
      const arrow = wsEl("span", "version-menu-arrow", "↗");
      arrow.setAttribute("aria-hidden", "true");
      item.appendChild(arrow);
      item.addEventListener("click", (event) => {
        event.stopPropagation();
        opts.onWordAction(action);
      });
      menu.appendChild(item);
    };
    addMenuItem("open", "ws-open-word", "ws.openInWord");
    addMenuItem("import", "ws-import-word", "ws.importFromWord");
    wordWrap.appendChild(menu);
    metaRight.appendChild(wordWrap);
  }

  metaBar.appendChild(metaRight);
  wrap.appendChild(metaBar);

  const isEditable = !payload.read_only && payload.can_edit;
  if (isEditable) {
    wrap.appendChild(wsEl("p", "ws-intro-hint", t(lang, "ws.introHint")));
  }

  const list = wsEl("div", "ws-point-list");
  payload.points.forEach((pt, pointIndex) => {
    const point = wsEl("section", "ws-point");
    point.dataset.sectionId = pt.section_id;

    const safeHeading = sanitizeUiText(pt.heading);
    const safeSubtitle = sanitizeUiText(pt.heading_subtitle);
    const safeGoal = sanitizeUiText(strVal(pt.goal), { multiline: true });
    const safeGuide = sanitizeUiText(strVal(pt.guide_paragraph), { multiline: true }).trim();
    const guideText = safeGuide || safeGoal;
    const guideParagraphs = guideText
      ? guideText
          .split(/\n+/)
          .map((part) => part.trim())
          .filter((part) => part.length > 0)
      : [];

    const header = wsEl("div", "ws-point-header");
    const titleWrap = wsEl("div", "ws-point-title-wrap");
    titleWrap.appendChild(wsEl("h2", "ws-point-heading", safeHeading));
    if (safeSubtitle && safeSubtitle !== safeHeading) {
      titleWrap.appendChild(wsEl("div", "ws-point-subtitle", safeSubtitle));
    }
    header.appendChild(titleWrap);
    if (pt.target_words > 0) {
      header.appendChild(
        wsEl("span", "ws-point-target", fmtWsTargetWords(lang, pt.target_words)),
      );
    }
    point.appendChild(header);

    if (guideParagraphs.length > 0 || pt.sources.length > 0) {
      const guideBlock = wsEl("div", "ws-guide-block");
      if (guideParagraphs.length > 0) {
        const labelKey =
          safeGuide.length > 0 && !pt.guide_is_fallback ? "ws.guideLabel" : "ws.guideFallbackLabel";
        guideBlock.appendChild(wsEl("div", "ws-guide-label", t(lang, labelKey)));
        for (const para of guideParagraphs) {
          guideBlock.appendChild(wsEl("p", "ws-point-goal", para));
        }
      }

      if (pt.sources.length > 0) {
        const srcRow = wsEl("div", "ws-source-links");
        srcRow.appendChild(wsEl("span", "ws-source-prefix", t(lang, "ws.sourcesPrefix")));
        pt.sources.forEach((src, idx) => {
          if (idx > 0) {
            srcRow.appendChild(wsEl("span", "ws-source-sep", "; "));
          }
          const safeCite = sanitizeUiText(src.short_citation);
          const link = wsEl("button", "ws-source-link", safeCite);
          link.type = "button";
          link.dataset.sourceId = src.source_id;
          link.title = sanitizeUiText(src.title) || safeCite;
          link.addEventListener("click", () => opts.onJumpToSource(src.source_id));
          srcRow.appendChild(link);
        });
        guideBlock.appendChild(srcRow);
      }

      point.appendChild(guideBlock);
    }

    const currentText = draftNotes.has(pt.section_id)
      ? (draftNotes.get(pt.section_id) ?? "")
      : sanitizeUiText(pt.note_text, { multiline: true });

    const textareaId = `ws-note-${pointIndex}`;
    if (isEditable) {
      const promptLabel = wsEl("label", "ws-note-prompt", t(lang, "ws.notePrompt"));
      promptLabel.setAttribute("for", textareaId);
      point.appendChild(promptLabel);
    }

    const textarea = wsEl("textarea", "ws-textarea");
    textarea.id = textareaId;
    textarea.rows = 4;
    textarea.value = currentText;
    textarea.dataset.sectionId = pt.section_id;
    textarea.placeholder = t(lang, "ws.placeholder");
    textarea.setAttribute("aria-label", fmtWsNoteAria(lang, safeHeading));
    textarea.disabled = !isEditable;
    autoResizeTextarea(textarea);

    const countEl = wsEl(
      "div",
      "ws-word-count",
      fmtWsWordCount(lang, countNoteWords(currentText)),
    );

    let similarityHint: HTMLParagraphElement | null = null;
    if (isEditable && guideParagraphs.length > 0) {
      similarityHint = wsEl("p", "ws-similarity-hint", t(lang, "ws.similarityHint"));
      similarityHint.setAttribute("role", "status");
      similarityHint.setAttribute("aria-live", "polite");
      similarityHint.hidden = !isNearlyIdenticalToGuide(currentText, guideText);
    }

    textarea.addEventListener("input", () => {
      const value = textarea.value;
      const wc = countNoteWords(value);
      draftNotes.set(pt.section_id, value);
      countEl.textContent = fmtWsWordCount(lang, wc);
      if (similarityHint) {
        similarityHint.hidden = !isNearlyIdenticalToGuide(value, guideText);
      }
      autoResizeTextarea(textarea);
      opts.onNoteInput(pt.section_id, value, wc);
    });

    point.appendChild(textarea);
    point.appendChild(countEl);
    if (similarityHint) {
      point.appendChild(similarityHint);
    }
    list.appendChild(point);
  });
  wrap.appendChild(list);

  if (!payload.read_only && payload.can_edit) {
    const footer = wsEl("div", "ws-footer");
    if (skipConfirmOpen) {
      const strip = wsEl("div", "ws-skip-confirm");
      strip.id = "ws-skip-confirm";
      strip.setAttribute("role", "region");
      strip.setAttribute("aria-label", t(lang, "ws.skipConfirmTitle"));

      const head = wsEl("div", "ws-skip-confirm-header");
      head.appendChild(wsEl("strong", "ws-skip-confirm-title", t(lang, "ws.skipConfirmTitle")));
      strip.appendChild(head);
      strip.appendChild(wsEl("p", "ws-skip-confirm-body", t(lang, "ws.skipConfirmBody")));

      const confirmActions = wsEl("div", "ws-skip-confirm-actions");
      const confirmBtn = wsEl(
        "button",
        "btn btn-compact btn-ws-skip-confirm",
        t(lang, "ws.skipConfirmAction"),
      );
      confirmBtn.type = "button";
      confirmBtn.dataset.focusKey = "ws-skip-confirm-btn";
      confirmBtn.disabled = isBusy;
      confirmBtn.addEventListener("click", () => opts.onConfirmSkip());

      const cancelBtn = wsEl(
        "button",
        "btn btn-compact btn-secondary",
        t(lang, "trash.cancelAction"),
      );
      cancelBtn.type = "button";
      cancelBtn.dataset.focusKey = "ws-skip-cancel-btn";
      cancelBtn.disabled = isBusy;
      cancelBtn.addEventListener("click", () => opts.onToggleSkipConfirm(false));

      confirmActions.appendChild(confirmBtn);
      confirmActions.appendChild(cancelBtn);
      strip.appendChild(confirmActions);
      footer.appendChild(strip);
    }

    const actions = wsEl("div", "ws-action-bar");
    const skipBtn = wsEl("button", "btn-text btn-text-secondary", t(lang, "ws.skip"));
    skipBtn.type = "button";
    skipBtn.dataset.focusKey = "ws-skip-btn";
    skipBtn.setAttribute("aria-expanded", String(skipConfirmOpen));
    skipBtn.setAttribute("aria-controls", "ws-skip-confirm");
    skipBtn.disabled = isBusy;
    skipBtn.addEventListener("click", () => opts.onToggleSkipConfirm(!skipConfirmOpen));

    const saveLabel = canSendMessage ? t(lang, "ws.saveAndDraft") : t(lang, "ws.saveNotes");
    const saveBtn = wsEl("button", "btn btn-primary", saveLabel);
    saveBtn.type = "button";
    saveBtn.disabled = isBusy;
    saveBtn.addEventListener("click", () => opts.onSaveAndDraft());

    actions.appendChild(skipBtn);
    actions.appendChild(saveBtn);
    footer.appendChild(actions);
    wrap.appendChild(footer);
  }

  return { root: wrap, statusEl };
}
