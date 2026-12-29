import { sanitizeUiText } from "./draft";
import {
  type UiLang,
  fmtCiteMissingFields,
  fmtCiteMoreIssues,
  fmtManualCount,
  fmtManualTooLong,
  fmtCiteUnsupportedTitle,
  localizeCiteOrigin,
  localizeReferencingStyle,
  t,
} from "./i18n";
import { el } from "./progress_views";

export type CitationVerdict = "" | "ready" | "needs_input" | "refused" | "manual_unverified";
export type SourceOrigin = "" | "crossref" | "openalex" | "pdf" | "user_entered" | "unverified";

export interface SourceCitationDiagnostic {
  code: string;
  severity: "error" | "warning" | "info";
  message: string;
  location: string;
  source_id: string;
  suggestion: string;
}

export interface ManualCitation {
  in_text: string;
  reference_text: string;
}

export interface SourceCitationInfo {
  source_id: string;
  formatted_reference: string;
  citation_style_id: string;
  citation_section_rule_id: string;
  citation_verdict: CitationVerdict;
  source_origin: SourceOrigin;
  missing_fields: string[];
  citation_diagnostics: SourceCitationDiagnostic[];
  manual_citation: ManualCitation | null;
}

export interface ManualCitationUiState {
  open: boolean;
  editing: boolean;
  clearConfirm: boolean;
  inText: string;
  referenceText: string;
  saving: boolean;
  validationError: string | null;
}

export const MANUAL_IN_TEXT_MAX = 200;
export const MANUAL_REF_MAX = 2000;
const MANUAL_WARN_RATIO = 0.8;
const MAX_VISIBLE_NOTE_LINES = 3;

export const READ_ONLY_MANUAL_REFUSAL_CODES = new Set([
  "version-archived-readonly",
  "module-archived",
  "archived-sequence",
  "reviewer-readonly",
]);

function isRec(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function sanitizeManualInText(raw: string): string {
  return sanitizeUiText(raw, { multiline: false }).replace(/\s+/g, " ").trim();
}

export function sanitizeManualReference(raw: string): string {
  return sanitizeUiText(raw, { multiline: true }).replace(/\r\n?/g, "\n").trim();
}

export function codePointLength(text: string): number {
  return [...text].length;
}

export function parseCitationVerdict(raw: unknown): CitationVerdict {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  return s === "ready" || s === "needs_input" || s === "refused" || s === "manual_unverified"
    ? s
    : "";
}

export function parseSourceOrigin(raw: unknown): SourceOrigin {
  const s = typeof raw === "string" ? raw.trim().toLowerCase() : "";
  return s === "crossref" ||
    s === "openalex" ||
    s === "pdf" ||
    s === "user_entered" ||
    s === "unverified"
    ? s
    : "";
}

export function parseManualCitation(raw: unknown): ManualCitation | null {
  if (!isRec(raw)) {
    return null;
  }
  const inText =
    typeof raw.in_text === "string" ? sanitizeManualInText(raw.in_text) : "";
  const refText =
    typeof raw.reference_text === "string" ? sanitizeManualReference(raw.reference_text) : "";
  if (!inText || !refText) {
    return null;
  }
  return { in_text: inText, reference_text: refText };
}

export function parseCitationDiagnostics(raw: unknown): SourceCitationDiagnostic[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const out: SourceCitationDiagnostic[] = [];
  for (const item of raw) {
    if (out.length >= 20) {
      break;
    }
    if (!isRec(item)) {
      continue;
    }
    const code = typeof item.code === "string" ? sanitizeUiText(item.code).trim() : "";
    const message =
      typeof item.message === "string"
        ? sanitizeUiText(item.message, { multiline: true }).trim()
        : "";
    if (!code && !message) {
      continue;
    }
    const sevRaw = typeof item.severity === "string" ? item.severity.trim().toLowerCase() : "";
    const severity: "error" | "warning" | "info" =
      sevRaw === "error" || sevRaw === "info" ? sevRaw : "warning";
    out.push({
      code,
      severity,
      message,
      location: typeof item.location === "string" ? sanitizeUiText(item.location).trim() : "",
      source_id: typeof item.source_id === "string" ? sanitizeUiText(item.source_id).trim() : "",
      suggestion:
        typeof item.suggestion === "string"
          ? sanitizeUiText(item.suggestion, { multiline: true }).trim()
          : "",
    });
  }
  return out;
}

export function hasUnsupportedSection(card: SourceCitationInfo): boolean {
  return card.citation_diagnostics.some(
    (diag) => diag.code.trim().toUpperCase() === "UNSUPPORTED_SECTION",
  );
}

export function isManualSaved(card: SourceCitationInfo): boolean {
  return card.citation_verdict === "manual_unverified" && card.manual_citation !== null;
}

export function isManualEligible(card: SourceCitationInfo): boolean {
  return card.citation_verdict === "refused" && hasUnsupportedSection(card);
}

interface NoteLine {
  message: string;
  suggestion: string;
}

const SEVERITY_RANK: Record<"error" | "warning" | "info", number> = {
  error: 0,
  warning: 1,
  info: 2,
};

function isMissingFieldDuplicate(diag: SourceCitationDiagnostic, missingSet: Set<string>): boolean {
  if (missingSet.size === 0) {
    return false;
  }
  const code = diag.code.trim().toLowerCase();
  if (!code) {
    return false;
  }
  for (const field of missingSet) {
    if (
      code === field ||
      code === `missing_${field}` ||
      code === `missing_field_${field}` ||
      code === `${field}_missing` ||
      code === `required_${field}`
    ) {
      return true;
    }
  }
  return false;
}

function diagnosticFallback(lang: UiLang, code: string, refusedOther: boolean): string {
  const upper = code.trim().toUpperCase();
  if (upper === "UNSUPPORTED_SECTION") {
    return t(lang, "cite.refused.unsupportedFallback");
  }
  if (upper === "UNVERIFIED_METADATA") {
    return t(lang, "cite.unverified.fallback");
  }
  if (refusedOther) {
    return t(lang, "cite.refused.otherFallback");
  }
  return "";
}

function collectNoteLines(
  lang: UiLang,
  card: SourceCitationInfo,
  opts: {
    includeMissingSentence: boolean;
    includeUnverified: boolean;
    unsupportedPrimary: boolean;
    refusedOther: boolean;
  },
): NoteLine[] {
  const lines: NoteLine[] = [];
  const missingSet = new Set(
    card.missing_fields.map((f) => f.trim().toLowerCase()).filter(Boolean),
  );
  if (opts.includeMissingSentence && card.missing_fields.length > 0) {
    const sentence = fmtCiteMissingFields(lang, card.missing_fields);
    if (sentence) {
      lines.push({ message: sentence, suggestion: "" });
    }
  }

  let sawUnverified = false;
  if (opts.unsupportedPrimary) {
    const unsupported = card.citation_diagnostics.find(
      (d) => d.code.trim().toUpperCase() === "UNSUPPORTED_SECTION",
    );
    const msg = unsupported?.message || t(lang, "cite.refused.unsupportedFallback");
    lines.push({ message: msg, suggestion: unsupported?.suggestion ?? "" });
    const rest = card.citation_diagnostics
      .filter((d) => d !== unsupported && !isMissingFieldDuplicate(d, missingSet))
      .sort((a, b) => SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity]);
    for (const d of rest) {
      const text = d.message || diagnosticFallback(lang, d.code, false);
      if (text) {
        lines.push({ message: text, suggestion: d.suggestion });
      }
    }
    return lines;
  }

  const ordered = card.citation_diagnostics
    .filter((d) => !isMissingFieldDuplicate(d, missingSet))
    .sort((a, b) => SEVERITY_RANK[a.severity] - SEVERITY_RANK[b.severity]);

  for (const d of ordered) {
    const upper = d.code.trim().toUpperCase();
    if (upper === "UNVERIFIED_METADATA") {
      sawUnverified = true;
    }
    const text = d.message || diagnosticFallback(lang, d.code, opts.refusedOther);
    if (text) {
      lines.push({ message: text, suggestion: d.suggestion });
    }
  }

  if (opts.includeUnverified && !sawUnverified) {
    lines.push({ message: t(lang, "cite.unverified.fallback"), suggestion: "" });
  }
  if (opts.refusedOther && lines.length === 0) {
    lines.push({ message: t(lang, "cite.refused.otherFallback"), suggestion: "" });
  }
  return lines;
}

function appendRuleLine(
  parent: HTMLElement,
  template: string,
  styleLabel: string,
  ruleId: string,
): void {
  const parts = template.split("{rule}");
  for (let i = 0; i < parts.length; i += 1) {
    if (parts[i]) {
      parent.appendChild(document.createTextNode(parts[i].replace("{style}", styleLabel)));
    }
    if (i < parts.length - 1) {
      parent.appendChild(el("span", "cite-key-mono", ruleId));
    }
  }
}

function buildInfoLine(
  lang: UiLang,
  styleLabel: string,
  ruleId: string,
  origin: SourceOrigin,
  showOrigin: boolean,
): HTMLElement | null {
  const originText = showOrigin ? localizeCiteOrigin(lang, origin) : "";
  if (!styleLabel && !ruleId && !originText) {
    return null;
  }
  const p = el("p", "cite-prov");
  const ruleLineTemplate = t(lang, "cite.prov.rule");
  const joinTemplate = t(lang, "cite.prov.line");
  const hasRulePart = Boolean(ruleId);
  const appendBase = (): void => {
    if (styleLabel && hasRulePart) {
      appendRuleLine(p, ruleLineTemplate, styleLabel, ruleId);
    } else if (hasRulePart) {
      p.appendChild(el("span", "cite-key-mono", ruleId));
    } else if (styleLabel) {
      p.appendChild(document.createTextNode(styleLabel));
    }
  };

  if (!originText) {
    appendBase();
    return p;
  }
  if (!styleLabel && !hasRulePart) {
    p.appendChild(
      origin === "unverified"
        ? el("span", "cite-prov-warn", originText)
        : document.createTextNode(originText),
    );
    return p;
  }

  const pieces = joinTemplate.split("{origin}");
  for (let i = 0; i < pieces.length; i += 1) {
    const seg = pieces[i];
    if (seg.includes("{rule}")) {
      const sub = seg.split("{rule}");
      for (let j = 0; j < sub.length; j += 1) {
        if (sub[j]) {
          p.appendChild(document.createTextNode(sub[j]));
        }
        if (j < sub.length - 1) {
          appendBase();
        }
      }
    } else if (seg) {
      p.appendChild(document.createTextNode(seg));
    }
    if (i < pieces.length - 1) {
      p.appendChild(
        origin === "unverified"
          ? el("span", "cite-prov-warn", originText)
          : document.createTextNode(originText),
      );
    }
  }
  return p;
}

function buildSingleNote(
  lang: UiLang,
  title: string,
  lines: NoteLine[],
  isError: boolean,
): HTMLElement {
  const note = el("div", isError ? "attention-item attention-item-error" : "attention-item");
  if (title) {
    note.appendChild(el("div", "attention-title", title));
  }
  const visible = lines.slice(0, MAX_VISIBLE_NOTE_LINES);
  const overflow = lines.slice(MAX_VISIBLE_NOTE_LINES);
  const appendLine = (container: HTMLElement, line: NoteLine): void => {
    const row = el("div", "attention-diag");
    row.appendChild(el("p", "attention-reason", line.message));
    if (line.suggestion) {
      row.appendChild(el("p", "attention-diag-suggestion", line.suggestion));
    }
    container.appendChild(row);
  };
  for (const line of visible) {
    appendLine(note, line);
  }
  if (overflow.length > 0) {
    const more = el("details", "disclosure-inline");
    more.appendChild(el("summary", "details-summary", fmtCiteMoreIssues(lang, overflow.length)));
    const moreBody = el("div", "attention-more-body");
    for (const line of overflow) {
      appendLine(moreBody, line);
    }
    more.appendChild(moreBody);
    note.appendChild(more);
  }
  return note;
}

export interface CitationDetailsCallbacks {
  getUiState: (sourceId: string) => ManualCitationUiState;
  setUiState: (sourceId: string, patch: Partial<ManualCitationUiState>) => void;
  onSave: (sourceId: string, inText: string, referenceText: string) => void;
  onClear: (sourceId: string) => void;
  onCancelForm: (sourceId: string, mode: "create" | "edit") => void;
  onStartEdit: (sourceId: string, current: ManualCitation) => void;
  onRequestClear: (sourceId: string) => void;
  onCancelClear: (sourceId: string) => void;
  makeCopyButton: (copyKey: string, textToCopy: string, multiline: boolean) => HTMLButtonElement;
}

function syncCounter(
  lang: UiLang,
  counterEl: HTMLElement,
  errEl: HTMLElement,
  len: number,
  max: number,
): boolean {
  const show = len >= Math.ceil(max * MANUAL_WARN_RATIO);
  const over = len > max;
  counterEl.hidden = !show;
  counterEl.textContent = show ? fmtManualCount(lang, len, max) : "";
  counterEl.classList.toggle("is-over", over);
  if (show) {
    counterEl.setAttribute("aria-live", "polite");
  } else {
    counterEl.removeAttribute("aria-live");
  }
  errEl.hidden = !over;
  errEl.textContent = over ? fmtManualTooLong(lang, max) : "";
  return over;
}

function buildManualEntryForm(
  lang: UiLang,
  sourceId: string,
  state: ManualCitationUiState,
  mode: "create" | "edit",
  cb: CitationDetailsCallbacks,
): HTMLElement {
  const form = el("div", "manual-form");
  form.appendChild(el("p", "manual-hint", t(lang, "manual.hint")));

  const inField = el("div", "manual-field");
  const safeId = sourceId.replace(/[^A-Za-z0-9_-]/g, "") || "source";
  const inId = `manual-intext-${safeId}`;
  const refId = `manual-ref-${safeId}`;

  const inLabel = document.createElement("label");
  inLabel.className = "section-label";
  inLabel.htmlFor = inId;
  inLabel.textContent = t(lang, "manual.inText");
  const inInput = document.createElement("textarea");
  inInput.id = inId;
  inInput.className = "ws-textarea manual-field-textarea";
  inInput.rows = 1;
  inInput.value = state.inText;
  inInput.disabled = state.saving;
  inInput.dataset.manualSourceId = sourceId;
  inInput.dataset.manualField = "in_text";
  const inCounter = el("div", "char-count");
  const inError = el("div", "manual-field-error");
  inError.hidden = true;
  inField.appendChild(inLabel);
  inField.appendChild(inInput);
  inField.appendChild(inCounter);
  inField.appendChild(inError);
  form.appendChild(inField);

  const refField = el("div", "manual-field");
  const refLabel = document.createElement("label");
  refLabel.className = "section-label";
  refLabel.htmlFor = refId;
  refLabel.textContent = t(lang, "manual.reference");
  const refInput = document.createElement("textarea");
  refInput.id = refId;
  refInput.className = "ws-textarea manual-field-textarea";
  refInput.rows = 4;
  refInput.value = state.referenceText;
  refInput.disabled = state.saving;
  refInput.dataset.manualSourceId = sourceId;
  refInput.dataset.manualField = "reference_text";
  const refCounter = el("div", "char-count");
  const refError = el("div", "manual-field-error");
  refError.hidden = true;
  refField.appendChild(refLabel);
  refField.appendChild(refInput);
  refField.appendChild(refCounter);
  refField.appendChild(refError);
  form.appendChild(refField);

  const formError = el("div", "manual-field-error");
  formError.hidden = !state.validationError;
  formError.textContent = state.validationError ?? "";
  form.appendChild(formError);

  const actions = el("div", "manual-actions");
  const saveBtn = el("button", "btn btn-primary", t(lang, "shared.save"));
  saveBtn.type = "button";
  saveBtn.dataset.focusKey = `manual-save:${sourceId}`;
  const cancelBtn = el("button", "btn-text btn-text-secondary", t(lang, "manual.cancel"));
  cancelBtn.type = "button";
  cancelBtn.dataset.focusKey = `manual-cancel:${sourceId}`;
  cancelBtn.disabled = state.saving;
  actions.appendChild(saveBtn);
  actions.appendChild(cancelBtn);
  form.appendChild(actions);

  const syncValidation = (): void => {
    const cleanIn = sanitizeManualInText(inInput.value);
    const cleanRef = sanitizeManualReference(refInput.value);
    const inLen = codePointLength(cleanIn);
    const refLen = codePointLength(cleanRef);
    const inOver = syncCounter(lang, inCounter, inError, inLen, MANUAL_IN_TEXT_MAX);
    const refOver = syncCounter(lang, refCounter, refError, refLen, MANUAL_REF_MAX);
    saveBtn.disabled = state.saving || inLen === 0 || refLen === 0 || inOver || refOver;
  };
  syncValidation();

  const onInput = (): void => {
    formError.hidden = true;
    formError.textContent = "";
    cb.setUiState(sourceId, {
      inText: inInput.value,
      referenceText: refInput.value,
      validationError: null,
    });
    syncValidation();
  };
  inInput.addEventListener("input", onInput);
  refInput.addEventListener("input", onInput);

  saveBtn.addEventListener("click", () => {
    const cleanIn = sanitizeManualInText(inInput.value);
    const cleanRef = sanitizeManualReference(refInput.value);
    const inLen = codePointLength(cleanIn);
    const refLen = codePointLength(cleanRef);
    if (inLen === 0 || refLen === 0) {
      formError.hidden = false;
      formError.textContent = t(lang, "manual.empty");
      cb.setUiState(sourceId, { validationError: formError.textContent });
      return;
    }
    if (inLen > MANUAL_IN_TEXT_MAX || refLen > MANUAL_REF_MAX) {
      syncValidation();
      return;
    }
    cb.onSave(sourceId, cleanIn, cleanRef);
  });

  cancelBtn.addEventListener("click", () => {
    cb.onCancelForm(sourceId, mode);
  });

  return form;
}

export function buildCitationDetailsSection(params: {
  lang: UiLang;
  card: SourceCitationInfo;
  referencingStyle: string;
  referencingStyleLabel: string;
  readOnly: boolean;
  callbacks: CitationDetailsCallbacks;
}): HTMLElement | null {
  const { lang, card, referencingStyle, referencingStyleLabel, readOnly, callbacks } = params;
  const styleId = card.citation_style_id || referencingStyle;
  const styleLabel = styleId
    ? localizeReferencingStyle(lang, styleId, referencingStyleLabel || styleId)
    : referencingStyleLabel;

  if (isManualSaved(card) && card.manual_citation) {
    const manual = card.manual_citation;
    const uiState = callbacks.getUiState(card.source_id);
    const refBlock = el("div", "section-block");
    const refHead = el("div", "section-header-row");
    const headLeft = el("div", "manual-head-left");
    headLeft.appendChild(el("h4", "section-label", t(lang, "card.reference")));
    const badge = el("span", "manual-badge");
    const dot = el("span", "status-dot status-dot-manual");
    dot.setAttribute("aria-hidden", "true");
    badge.appendChild(dot);
    badge.appendChild(document.createTextNode(t(lang, "manual.badge")));
    headLeft.appendChild(badge);
    refHead.appendChild(headLeft);
    if (!uiState.editing) {
      refHead.appendChild(
        callbacks.makeCopyButton(card.source_id, manual.reference_text, true),
      );
    }
    refBlock.appendChild(refHead);

    if (!readOnly && uiState.editing) {
      refBlock.appendChild(buildManualEntryForm(lang, card.source_id, uiState, "edit", callbacks));
      return refBlock;
    }

    refBlock.appendChild(el("p", "source-ref-block source-ref-multiline", manual.reference_text));

    const inTextRow = el("div", "manual-intext-row");
    const inTextMain = el("div", "manual-intext-main");
    inTextMain.appendChild(el("span", "manual-intext-label", t(lang, "manual.inTextRow")));
    inTextMain.appendChild(el("span", "manual-intext-value", manual.in_text));
    inTextRow.appendChild(inTextMain);
    inTextRow.appendChild(
      callbacks.makeCopyButton(`${card.source_id}:intext`, manual.in_text, false),
    );
    refBlock.appendChild(inTextRow);
    refBlock.appendChild(el("p", "cite-prov", t(lang, "cite.origin.manual")));

    if (!readOnly) {
      if (uiState.clearConfirm) {
        const confirmRow = el("div", "manual-confirm-row");
        confirmRow.appendChild(el("span", "manual-confirm-text", t(lang, "manual.clearConfirm")));
        const confirmBtns = el("div", "manual-confirm-actions");
        const clearBtn = el("button", "btn-text btn-danger-text", t(lang, "manual.clear"));
        clearBtn.type = "button";
        clearBtn.dataset.focusKey = `manual-clear-confirm:${card.source_id}`;
        clearBtn.disabled = uiState.saving;
        clearBtn.addEventListener("click", () => {
          callbacks.onClear(card.source_id);
        });
        const keepBtn = el("button", "btn-text btn-text-secondary", t(lang, "manual.keep"));
        keepBtn.type = "button";
        keepBtn.dataset.focusKey = `manual-clear-keep:${card.source_id}`;
        keepBtn.disabled = uiState.saving;
        keepBtn.addEventListener("click", () => {
          callbacks.onCancelClear(card.source_id);
        });
        confirmBtns.appendChild(clearBtn);
        confirmBtns.appendChild(keepBtn);
        confirmRow.appendChild(confirmBtns);
        refBlock.appendChild(confirmRow);
      } else {
        const actions = el("div", "source-row-actions");
        const editBtn = el("button", "btn-text", t(lang, "manual.edit"));
        editBtn.type = "button";
        editBtn.dataset.focusKey = `manual-edit:${card.source_id}`;
        editBtn.addEventListener("click", () => {
          callbacks.onStartEdit(card.source_id, manual);
        });
        const clearBtn = el("button", "btn-text btn-danger-text", t(lang, "manual.clear"));
        clearBtn.type = "button";
        clearBtn.dataset.focusKey = `manual-clear:${card.source_id}`;
        clearBtn.addEventListener("click", () => {
          callbacks.onRequestClear(card.source_id);
        });
        actions.appendChild(editBtn);
        actions.appendChild(clearBtn);
        refBlock.appendChild(actions);
      }
    }
    return refBlock;
  }

  const unsupported = isManualEligible(card);
  const refusedOther = card.citation_verdict === "refused" && !unsupported;
  const isNeedsInput = card.citation_verdict === "needs_input";
  const isUnverified = card.source_origin === "unverified";
  const showRefBox = Boolean(card.formatted_reference) && !unsupported && !refusedOther;

  let infoLine: HTMLElement | null = null;
  let noteEl: HTMLElement | null = null;

  if (unsupported) {
    infoLine = buildInfoLine(lang, styleLabel, "", "", false);
    const lines = collectNoteLines(lang, card, {
      includeMissingSentence: false,
      includeUnverified: false,
      unsupportedPrimary: true,
      refusedOther: false,
    });
    noteEl = buildSingleNote(
      lang,
      fmtCiteUnsupportedTitle(lang, styleLabel || styleId),
      lines,
      false,
    );
  } else if (refusedOther) {
    infoLine = buildInfoLine(lang, styleLabel, "", "", false);
    const lines = collectNoteLines(lang, card, {
      includeMissingSentence: false,
      includeUnverified: false,
      unsupportedPrimary: false,
      refusedOther: true,
    });
    noteEl = buildSingleNote(lang, t(lang, "cite.refused.otherTitle"), lines, true);
  } else if (isNeedsInput) {
    infoLine = buildInfoLine(lang, styleLabel, card.citation_section_rule_id, "", false);
    const lines = collectNoteLines(lang, card, {
      includeMissingSentence: true,
      includeUnverified: isUnverified,
      unsupportedPrimary: false,
      refusedOther: false,
    });
    if (lines.length > 0) {
      noteEl = buildSingleNote(lang, t(lang, "cite.needsInput.title"), lines, false);
    }
  } else if (card.citation_verdict === "ready") {
    infoLine = buildInfoLine(
      lang,
      styleLabel,
      card.citation_section_rule_id,
      card.source_origin,
      Boolean(card.source_origin),
    );
    if (isUnverified) {
      const lines = collectNoteLines(lang, card, {
        includeMissingSentence: false,
        includeUnverified: true,
        unsupportedPrimary: false,
        refusedOther: false,
      });
      noteEl = buildSingleNote(lang, "", lines, false);
    }
  } else if (isUnverified || card.citation_diagnostics.length > 0) {
    infoLine = buildInfoLine(
      lang,
      styleLabel,
      card.citation_section_rule_id,
      card.source_origin,
      Boolean(card.source_origin),
    );
    const lines = collectNoteLines(lang, card, {
      includeMissingSentence: card.missing_fields.length > 0,
      includeUnverified: isUnverified,
      unsupportedPrimary: false,
      refusedOther: false,
    });
    if (lines.length > 0) {
      noteEl = buildSingleNote(lang, "", lines, false);
    }
  } else if (card.citation_style_id || card.citation_section_rule_id || card.source_origin) {
    infoLine = buildInfoLine(
      lang,
      styleLabel,
      card.citation_section_rule_id,
      card.source_origin,
      Boolean(card.source_origin),
    );
  }

  if (!showRefBox && !infoLine && !noteEl) {
    return null;
  }

  const refBlock = el("div", "section-block");
  const refHead = el("div", "section-header-row");
  refHead.appendChild(el("h4", "section-label", t(lang, "card.reference")));
  if (showRefBox) {
    refHead.appendChild(
      callbacks.makeCopyButton(card.source_id, card.formatted_reference, false),
    );
  }
  refBlock.appendChild(refHead);

  if (showRefBox) {
    refBlock.appendChild(el("p", "source-ref-block", card.formatted_reference));
  }
  if (infoLine) {
    refBlock.appendChild(infoLine);
  }
  if (noteEl) {
    refBlock.appendChild(noteEl);
  }

  if (unsupported) {
    if (readOnly) {
      refBlock.appendChild(el("p", "cite-prov", t(lang, "manual.readOnly")));
    } else {
      const uiState = callbacks.getUiState(card.source_id);
      const details = el("details", "manual-entry");
      details.open = uiState.open;
      const summary = el("summary", "details-summary", t(lang, "manual.open"));
      summary.dataset.focusKey = `manual-open:${card.source_id}`;
      details.appendChild(summary);
      details.appendChild(
        buildManualEntryForm(lang, card.source_id, uiState, "create", callbacks),
      );
      details.addEventListener("toggle", () => {
        callbacks.setUiState(card.source_id, { open: details.open });
      });
      refBlock.appendChild(details);
    }
  }

  return refBlock;
}
