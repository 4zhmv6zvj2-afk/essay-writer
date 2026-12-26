import { sanitizeUiText } from "./draft";
import {
  type UiLang,
  fmtWsMetaSummary,
  fmtWsNoteAria,
  fmtWsTargetWords,
  fmtWsWordCount,
  localizeKnownText,
  normalizeUiLang,
  t,
} from "./i18n";

export type WritingSheetStatus = "pending" | "imported" | "skipped";
export type SaveChipState = "idle" | "saving" | "autosaved" | "saved" | "unsaved" | "skipped" | "failed" | "readonly";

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

export function countNoteWords(text: string): number {
  if (!text) {
    return 0;
  }
  const matches = text.match(WORD_TOKEN_RE);
  return matches ? matches.length : 0;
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
  openExcerptByPoint: Map<string, string | null>;
  saveState: SaveChipState;
  isLoading: boolean;
  isBusy: boolean;
  canSendMessage: boolean;
  skipConfirmOpen: boolean;
  onNoteInput: (sectionId: string, text: string, wordCount: number) => void;
  onToggleSkipConfirm: (open: boolean) => void;
  onConfirmSkip: () => void;
  onSaveAndDraft: () => void;
}

function statusChipInfo(
  lang: UiLang,
  state: SaveChipState,
  payload: WritingSheetViewPayload,
): { label: string; cls: string } | null {
  if (payload.read_only || state === "readonly") {
    return { label: t(lang, "ws.statusReadOnly"), cls: "ws-status-chip ws-status-neutral" };
  }
  if (state === "saving") {
    return { label: t(lang, "ws.statusSaving"), cls: "ws-status-chip ws-status-neutral" };
  }
  if (state === "unsaved") {
    return { label: t(lang, "ws.statusUnsaved"), cls: "ws-status-chip ws-status-neutral" };
  }
  if (state === "autosaved") {
    return { label: t(lang, "ws.statusAutoSaved"), cls: "ws-status-chip ws-status-ok" };
  }
  if (state === "saved") {
    return { label: t(lang, "ws.statusSaved"), cls: "ws-status-chip ws-status-ok" };
  }
  if (state === "skipped") {
    return { label: t(lang, "ws.statusSkipped"), cls: "ws-status-chip ws-status-neutral" };
  }
  if (state === "failed") {
    return { label: t(lang, "ws.statusFailed"), cls: "ws-status-chip ws-status-danger" };
  }
  if (payload.writing_sheet_status === "imported") {
    return { label: t(lang, "ws.statusSaved"), cls: "ws-status-chip ws-status-ok" };
  }
  if (payload.writing_sheet_status === "skipped") {
    return { label: t(lang, "ws.statusSkipped"), cls: "ws-status-chip ws-status-neutral" };
  }
  return null;
}

export function applyStatusChip(
  chipEl: HTMLElement | null,
  lang: UiLang,
  state: SaveChipState,
  payload: WritingSheetViewPayload | null,
): void {
  if (!chipEl || !payload) {
    return;
  }
  const info = statusChipInfo(lang, state, payload);
  if (!info) {
    chipEl.hidden = true;
    chipEl.textContent = "";
    chipEl.className = "ws-status-chip";
    return;
  }
  chipEl.hidden = false;
  chipEl.className = info.cls;
  chipEl.textContent = info.label;
}

export function renderExcerptPeek(lang: UiLang, src: WritingSheetSourceRef): HTMLElement {
  const safeCite = sanitizeUiText(src.short_citation);
  const safePage = src.page ? sanitizeUiText(src.page) : "";
  const safeTitle = sanitizeUiText(src.title);
  const safeSummary = sanitizeUiText(src.summary, { multiline: true }).trim();
  const safeExcerpt = sanitizeUiText(src.excerpt, { multiline: true }).trim();

  const box = wsEl("div", "ws-excerpt-peek");
  box.setAttribute("role", "region");
  box.setAttribute("aria-label", `${t(lang, "ws.excerptLabel")}: ${safeCite}`);

  const head = wsEl("div", "ws-excerpt-head");
  head.appendChild(wsEl("strong", "ws-excerpt-cite", safeCite));
  if (safePage) {
    const pageText =
      lang === "zh-HK" ? `第 ${safePage} 頁` : lang === "zh-CN" ? `第 ${safePage} 页` : `p. ${safePage}`;
    head.appendChild(wsEl("span", "ws-excerpt-page", pageText));
  }
  box.appendChild(head);

  if (safeTitle) {
    box.appendChild(wsEl("div", "ws-excerpt-title", safeTitle));
  }
  if (safeSummary.length > 0) {
    box.appendChild(wsEl("p", "ws-peek-summary", safeSummary));
    if (safeExcerpt) {
      const orig = wsEl("p", "ws-peek-original-quote");
      if (lang !== "en") {
        orig.appendChild(wsEl("strong", undefined, `${t(lang, "ws.originalQuoteLabel")} `));
      }
      orig.appendChild(document.createTextNode(`“${safeExcerpt}”`));
      box.appendChild(orig);
    }
  } else {
    const bodyText = safeExcerpt ? `“${safeExcerpt}”` : t(lang, "ws.noExcerpt");
    box.appendChild(wsEl("p", "ws-excerpt-body", bodyText));
  }
  return box;
}

export function renderWritingSheetTab(opts: WritingSheetRenderCallbacks): {
  root: HTMLElement;
  statusChipEl: HTMLElement | null;
} {
  const {
    lang,
    payload,
    draftNotes,
    openExcerptByPoint,
    saveState,
    isLoading,
    isBusy,
    canSendMessage,
    skipConfirmOpen,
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
    return { root: wrap, statusChipEl: null };
  }

  if (!payload.plan_approved || payload.points.length === 0) {
    const message = payload.empty_reason
      ? localizeKnownText(lang, sanitizeUiText(payload.empty_reason))
      : !payload.plan_approved
        ? t(lang, "ws.beforePlan")
        : t(lang, "ws.noPoints");
    wrap.appendChild(wsEl("div", "empty-state", message));
    return { root: wrap, statusChipEl: null };
  }

  const metaBar = wsEl("div", "ws-meta-bar");
  const metaSummary = wsEl(
    "div",
    "ws-meta-summary",
    fmtWsMetaSummary(lang, payload.points.length, payload.target_words),
  );
  metaBar.appendChild(metaSummary);

  const statusChipEl = wsEl("span", "ws-status-chip");
  statusChipEl.id = "ws-status-chip";
  statusChipEl.setAttribute("role", "status");
  statusChipEl.setAttribute("aria-live", "polite");
  applyStatusChip(statusChipEl, lang, saveState, payload);
  metaBar.appendChild(statusChipEl);
  wrap.appendChild(metaBar);

  const list = wsEl("div", "ws-card-list");
  for (const pt of payload.points) {
    const card = wsEl("section", "ws-card");
    card.dataset.sectionId = pt.section_id;

    const safeHeading = sanitizeUiText(pt.heading);
    const safeSubtitle = sanitizeUiText(pt.heading_subtitle);
    const safeGoal = sanitizeUiText(pt.goal, { multiline: true });

    const header = wsEl("div", "ws-card-header");
    const titleWrap = wsEl("div", "ws-card-title-wrap");
    titleWrap.appendChild(wsEl("h2", "ws-card-heading", safeHeading));
    if (safeSubtitle && safeSubtitle !== safeHeading) {
      titleWrap.appendChild(wsEl("div", "ws-card-subtitle", safeSubtitle));
    }
    header.appendChild(titleWrap);
    if (pt.target_words > 0) {
      header.appendChild(
        wsEl("span", "ws-card-target", fmtWsTargetWords(lang, pt.target_words)),
      );
    }
    card.appendChild(header);

    if (safeGoal) {
      card.appendChild(wsEl("p", "ws-card-goal", safeGoal));
    }

    if (pt.sources.length > 0) {
      const chipRow = wsEl("div", "ws-source-row");
      const peekHost = wsEl("div", "ws-peek-host");
      const activeSid = openExcerptByPoint.get(pt.section_id) ?? null;

      const renderPeek = (sid: string | null): void => {
        peekHost.textContent = "";
        if (!sid) {
          return;
        }
        const matched = pt.sources.find((s) => s.source_id === sid);
        if (matched) {
          peekHost.appendChild(renderExcerptPeek(lang, matched));
        }
      };

      const buttons: Array<{ sid: string; btn: HTMLButtonElement }> = [];
      for (const src of pt.sources) {
        const isOpen = activeSid === src.source_id;
        const safeCite = sanitizeUiText(src.short_citation);
        const btn = wsEl("button", "ws-source-chip", safeCite);
        btn.type = "button";
        btn.title = safeCite;
        btn.setAttribute("aria-pressed", String(isOpen));
        btn.setAttribute("aria-expanded", String(isOpen));
        btn.addEventListener("click", () => {
          const nextSid = openExcerptByPoint.get(pt.section_id) === src.source_id
            ? null
            : src.source_id;
          openExcerptByPoint.set(pt.section_id, nextSid);
          for (const entry of buttons) {
            const open = entry.sid === nextSid;
            entry.btn.setAttribute("aria-pressed", String(open));
            entry.btn.setAttribute("aria-expanded", String(open));
          }
          renderPeek(nextSid);
        });
        buttons.push({ sid: src.source_id, btn });
        chipRow.appendChild(btn);
      }
      card.appendChild(chipRow);
      renderPeek(activeSid);
      card.appendChild(peekHost);
    }

    const currentText = draftNotes.has(pt.section_id)
      ? (draftNotes.get(pt.section_id) ?? "")
      : sanitizeUiText(pt.note_text, { multiline: true });

    const textarea = wsEl("textarea", "ws-textarea");
    textarea.rows = 3;
    textarea.value = currentText;
    textarea.dataset.sectionId = pt.section_id;
    textarea.placeholder = t(lang, "ws.placeholder");
    textarea.setAttribute("aria-label", fmtWsNoteAria(lang, safeHeading));
    textarea.disabled = payload.read_only || !payload.can_edit;

    const countEl = wsEl(
      "div",
      "ws-word-count",
      fmtWsWordCount(lang, countNoteWords(currentText)),
    );

    textarea.addEventListener("input", () => {
      const value = textarea.value;
      const wc = countNoteWords(value);
      draftNotes.set(pt.section_id, value);
      countEl.textContent = fmtWsWordCount(lang, wc);
      opts.onNoteInput(pt.section_id, value, wc);
    });

    card.appendChild(textarea);
    card.appendChild(countEl);
    list.appendChild(card);
  }
  wrap.appendChild(list);

  if (!payload.read_only && payload.can_edit) {
    const actions = wsEl("div", "ws-action-bar");
    const skipBtn = wsEl("button", "btn btn-secondary", t(lang, "ws.skip"));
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
    wrap.appendChild(actions);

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
      wrap.appendChild(strip);
    }
  }

  return { root: wrap, statusChipEl };
}
