import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import { z } from "zod";
import {
  type UiLang,
  fmtCheckSummaryAria,
  fmtDraftCitationKicker,
  fmtEdgeAriaLabel,
  fmtFromPaperLabel,
  fmtHideCheckedItems,
  fmtMoreDraftCitations,
  fmtOpenWordAria,
  fmtRoundPillLabel,
  fmtScoreStat,
  fmtSecondCheckConflict,
  fmtSecondCheckNotCovered,
  fmtSecondCheckOverclaim,
  fmtSecondCheckSupported,
  fmtSecondCheckUncertain,
  fmtSectionCitationCount,
  fmtShowCheckedItems,
  fmtVerifyTooltip,
  fmtVersionCurrent,
  fmtVersionReadOnly,
  fmtWordingIssues,
  fmtWsHandoffMessage,
  localizeCheckLabel,
  localizeCheckStageTitle,
  localizeDeliverableLabel,
  localizeKnownText,
  localizeMove,
  localizePhase,
  localizeReferencingStyle,
  normalizeUiLang,
  t,
} from "./i18n";
import {
  type DraftAskScope,
  type DraftDrawerMode,
  type DraftSentenceView,
  type DraftViewPayload,
  MAX_ASK_TOTAL_CHARS,
  UNTRUSTED_FENCE_CLOSE,
  UNTRUSTED_FENCE_OPEN,
  buildDraftAskMessage,
  buildDraftExportMessage,
  buildDraftModelContextText,
  buildDraftReviewMessage,
  findSentenceInPayload,
  isDraftSentenceInteractive,
  normalizeSingleLineEdit,
  parseDraftPayload,
  renderDraftTab,
  sanitizeSingleLine,
  sanitizeUiText,
} from "./draft";
import {
  type SaveChipState,
  type WritingSheetViewPayload,
  applyStatusChip,
  parseWritingSheetPayload,
  renderWritingSheetTab,
} from "./writing_sheet";

type SourceStatus = "cited" | "planned" | "unused";
type SourceVerificationStatus =
  | "reviewed_supported"
  | "review_no_flags"
  | "review_flagged"
  | "review_outdated"
  | "unreviewed";
type FilterKey = "all" | SourceStatus;
type TabKey = "progress" | "sources" | "writing_sheet" | "draft";
type FlowNodeId = "you" | "writer" | "fact_check" | "reviewer" | "final";
type ActivityTone = "neutral" | "info" | "ok" | "warn" | "danger";

interface ActivityRoleSummary {
  role_id: "you" | "writer" | "fact_check" | "reviewer";
  label: string;
  description: string;
  badge: string;
  status_label: string;
  tone: ActivityTone;
  step_count: number;
}

interface ActivityFlowEdge {
  edge_id: string;
  from_node: FlowNodeId;
  to_node: FlowNodeId;
  label: string;
  tone: ActivityTone;
  active: boolean;
  event_ids: string[];
}

interface ActivityRequestedChange {
  section_label: string;
  reason: string;
  excerpt: string;
  suggested_action: string;
  severity: "blocker" | "advisory";
}

interface ActivityClaimCheck {
  section_label: string;
  source_id: string;
  status_label: "Supported" | "Advisory" | "Needs revision";
  essay_claim: string;
  source_says: string;
  suggested_fix: string;
  severity: "blocker" | "advisory";
}

interface ActivityDeliverable {
  key: string;
  label: string;
  filename: string;
  file_uri: string | null;
}

interface ActivityTimelineEvent {
  event_id: string;
  kind: string;
  sender_role: "you" | "writer" | "fact_check" | "reviewer";
  recipient_role: FlowNodeId;
  sender_label: string;
  recipient_label: string;
  title: string;
  summary: string;
  timestamp: string;
  round_label: string;
  review_round: number | null;
  status_label: string;
  tone: ActivityTone;
  draft_match_label: string;
  draft_is_current: boolean;
  updated_sections: string[];
  examiner_summary: string;
  requested_changes: ActivityRequestedChange[];
  claim_checks: ActivityClaimCheck[];
  fact_check_items: string[];
  deliverables: ActivityDeliverable[];
}

interface FinalWordReadiness {
  is_ready: boolean;
  headline: string;
  detail: string;
  status_label: string;
  tone: ActivityTone;
  deliverables: ActivityDeliverable[];
}

interface DecisionCheckPill {
  label: string;
  count: number;
  tone: ActivityTone;
}

interface DecisionCheckItem {
  status_label: string;
  tone: ActivityTone;
  source_label: string;
  claim_text: string;
  source_quote: string;
  section_label: string;
}

interface DecisionCheckStageSummary {
  stage_id: "plan_check" | "claim_check" | "pdf_page_check";
  title: string;
  checked_count: number | null;
  issue_count: number;
  pills: DecisionCheckPill[];
  items: DecisionCheckItem[];
}

interface DecisionChecksSummary {
  papers_ranked: number | null;
  plan_check: DecisionCheckStageSummary | null;
  claim_check: DecisionCheckStageSummary | null;
  pdf_page_check: DecisionCheckStageSummary | null;
  used_local_backup: boolean;
  verified_pdf_count: number;
  cited_count: number;
  quote_count: number;
  missing_pdf_count: number;
  retracted_count: number;
}

interface ActivityViewPayload {
  schema_version: number;
  ui_language: string;
  roles: ActivityRoleSummary[];
  flow_edges: ActivityFlowEdge[];
  events: ActivityTimelineEvent[];
  readiness: FinalWordReadiness;
  latest_draft_number: number | null;
  review_round_count: number;
  empty_reason: string | null;
  decision_checks: DecisionChecksSummary | null;
}

type FlowSelection =
  | { kind: "node"; id: FlowNodeId }
  | { kind: "edge"; id: string };

interface EssayProjectOption {
  essay_id: string;
  module: string;
  title: string;
  phase: string;
  version_archived: boolean;
  status_label: string;
  read_only: boolean;
}

interface SourceUsageClaim {
  claim_id: string;
  section_id: string;
  section_heading: string;
  rhetorical_move: string;
  claim_text: string;
  page: string | null;
  quote_or_fact: string;
}

interface SourceUsageSection {
  section_id: string;
  heading: string;
  pages: string[];
  citation_count: number;
}

interface SourceDraftCitation {
  section_id: string;
  section_heading: string;
  sentence_id: string | null;
  text: string;
  page: string | null;
  kind: "sentence" | "visual";
  backing_quote: string;
  backing_page: string | null;
}

interface SourceReviewNote {
  section_id: string;
  sentence_id: string | null;
  severity: string;
  essay_claim: string;
  source_says: string;
  suggested_fix: string;
}

interface SourceDecisionVerdicts {
  supported: number;
  overclaims: number;
  contradicted: number;
  not_addressed: number;
  uncertain: number;
  total: number;
}

interface SourceCardView {
  source_id: string;
  status: SourceStatus;
  retracted: boolean;
  missing_pdf: boolean;
  pdf_file_uri: string | null;
  title: string;
  authors: string[];
  year: string;
  short_citation: string;
  doi: string | null;
  journal: string | null;
  locator: string;
  formatted_reference: string;
  key_findings: string[];
  planned_claims: SourceUsageClaim[];
  draft_sections: SourceUsageSection[];
  draft_citations: SourceDraftCitation[];
  review_notes: SourceReviewNote[];
  verification_status: SourceVerificationStatus | null;
  decision_verdicts: SourceDecisionVerdicts | null;
  translated_title: string;
  summary_localized: string;
  quotes: string[];
  printed_pages: string[];
}

interface SourcesCounts {
  total: number;
  cited: number;
  planned: number;
  unused: number;
  retracted: number;
  missing_pdf: number;
}

interface DecisionAuditLane {
  stage: string;
  provider: string;
  model: string;
  prompt_version: string;
}

interface DecisionAuditSummary {
  lanes: DecisionAuditLane[];
  fallback_hop_count: number;
  fallback_to_local_count: number;
}

type TrashScope = "module" | "version" | "";

interface SourcesViewPayload {
  schema_version: number;
  ui_language: UiLang;
  active_essay_id: string | null;
  essay_title: string;
  essay_question: string;
  phase: string;
  referencing_style: string;
  referencing_style_label: string;
  read_only: boolean;
  can_trash_archived: boolean;
  trash_scope: TrashScope;
  trash_state_sha256: string;
  review_passed: boolean | null;
  review_is_current: boolean;
  projects: EssayProjectOption[];
  counts: SourcesCounts;
  sources: SourceCardView[];
  empty_reason: string | null;
  manuscript_revision: number | null;
  manuscript_sha_short: string;
  review_sha_short: string;
  decision_ai_audit: DecisionAuditSummary | null;
  activity: ActivityViewPayload | null;
}

const ToggleAuxPaneResultSchema = z
  .object({
    isError: z.boolean().optional(),
  })
  .passthrough();

function formatMove(move: string): string {
  return localizeMove(currentLang, move);
}

function prettifySectionId(sectionId: string): string {
  const cleaned = sectionId.trim().replace(/[_-]+/g, " ");
  if (!cleaned) {
    return "";
  }
  return cleaned
    .split(/\s+/)
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ");
}

function sectionHeadingForNote(card: SourceCardView, sectionId: string): string {
  const target = sectionId.trim();
  if (!target) {
    return "";
  }
  for (const sec of card.draft_sections) {
    if (sec.section_id === target && sec.heading.trim()) {
      return sec.heading.trim();
    }
  }
  for (const cit of card.draft_citations) {
    if (cit.section_id === target && cit.section_heading.trim()) {
      return cit.section_heading.trim();
    }
  }
  for (const claim of card.planned_claims) {
    if (claim.section_id === target && claim.section_heading.trim()) {
      return claim.section_heading.trim();
    }
  }
  return prettifySectionId(target);
}

const STATUS_LABELS: Record<SourceStatus, string> = {
  cited: "Cited",
  planned: "Planned",
  unused: "Unused",
};

const app = new App({ name: "Essay Writer Sources", version: "0.20.10" }, {});

let currentPayload: SourcesViewPayload | null = null;
let currentLang: UiLang = "en";
let activeTab: TabKey = "progress";
let activeFilter: FilterKey = "all";
let flowSelection: FlowSelection | null = null;
let selectedEventId: string | null = null;
let selectedForEssayId: string | null = null;
let pendingFocusKey: string | null = null;
const checkStageOpenByEssay = new Map<string, boolean>();
let requestSeq = 0;
let manualSwitchSeq: number | null = null;
let selectedEssayId: string | undefined;
let isLoading = false;
let canOpenPdfPane = true;
let canUpdateModelContext = false;
let canSendMessage = false;

let wsPayload: WritingSheetViewPayload | null = null;
let wsEssayId: string | null = null;
let wsLoading = false;
let wsBusy = false;
let wsStale = false;
let wsSkipConfirmOpen = false;
let wsSaveState: SaveChipState = "idle";
let wsLoadSeq = 0;
let wsSaveSeq = 0;
let wsAutoSaveTimer: number | null = null;
let wsStatusChipEl: HTMLElement | null = null;
const wsDraftNotes = new Map<string, string>();
const wsOpenExcerptByPoint = new Map<string, string | null>();
const WS_AUTOSAVE_DEBOUNCE_MS = 1200;

let draftPayload: DraftViewPayload | null = null;
let draftEssayId: string | null = null;
let draftSectionId: string | null = null;
let draftFlaggedOnly = false;
let draftQuery = "";
let draftSearchTimer: number | null = null;
let draftLoading = false;
let draftSaving = false;
let draftSending = false;
let draftStale = false;
let draftEditDirty = false;
let draftLoadSeq = 0;
let draftSaveSeq = 0;
let draftSelectedKey: { sectionId: string; sentenceId: string } | null = null;
let draftDrawerMode: DraftDrawerMode = "ask";
let draftAskScope: DraftAskScope = "sentence";
let draftAskText = "";
let draftEditText = "";
let draftEditError: string | null = null;
const DRAFT_SEARCH_DEBOUNCE_MS = 300;
let trashConfirmOpenForEssayId: string | null = null;
let trashInFlight = false;
let trashOpSeq = 0;
let isImeComposing = false;
let pendingDeferredRender = false;
let lastSrAnnouncement = "";

const projectSelectLabel = document.querySelector(
  'label[for="project-select"]',
) as HTMLLabelElement | null;
const versionSelectWrap = document.getElementById("version-select-wrap") as HTMLElement;
const versionSelectLabel = document.querySelector(
  'label[for="version-select"]',
) as HTMLLabelElement | null;
const tabRowEl = document.getElementById("tab-row") as HTMLElement | null;

const projectSelect = document.getElementById("project-select") as HTMLSelectElement;
const versionSelect = document.getElementById("version-select") as HTMLSelectElement;
const refreshBtn = document.getElementById("refresh-btn") as HTMLButtonElement;
const tabSourcesBtn = document.getElementById("tab-sources") as HTMLButtonElement;
const tabProgressBtn = document.getElementById("tab-progress") as HTMLButtonElement;
const tabWritingSheetBtn = document.getElementById("tab-writing-sheet") as HTMLButtonElement;
const tabDraftBtn = document.getElementById("tab-draft") as HTMLButtonElement;
const filterRow = document.getElementById("filter-row") as HTMLElement;
const noticeBar = document.getElementById("notice-bar") as HTMLDivElement;
const contentEl = document.getElementById("content") as HTMLElement;
const srLiveEl = document.getElementById("sr-live") as HTMLDivElement | null;

contentEl.addEventListener("compositionstart", () => {
  isImeComposing = true;
});
contentEl.addEventListener("compositionend", (event) => {
  isImeComposing = false;
  const target = event.target;
  if (target instanceof HTMLInputElement && target.id === "draft-search-input") {
    scheduleDraftSearch(target.value);
  }
  if (pendingDeferredRender) {
    pendingDeferredRender = false;
    render();
  }
});
contentEl.addEventListener("focusout", () => {
  isImeComposing = false;
});

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function asString(value: unknown, fallback = ""): string {
  return typeof value === "string" ? value : fallback;
}

function asOptString(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

function asBool(value: unknown, fallback = false): boolean {
  return typeof value === "boolean" ? value : fallback;
}

function asInt(value: unknown, fallback = 0): number {
  return typeof value === "number" && Number.isFinite(value) ? Math.trunc(value) : fallback;
}

function asStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) {
    return [];
  }
  return value.filter((item): item is string => typeof item === "string");
}

const MAX_ASK_LABEL_CHARS = 120;
const MAX_ASK_FIELD_CHARS = 500;
const MAX_ASK_FINDING_CHARS = 400;

const FORBIDDEN_CTRL_BIDI_RE =
  /[\u0000-\u001f\u007f-\u009f\u180e\u2028\u2029\p{Cf}]/u;

function hasForbiddenControlOrBidi(text: string): boolean {
  return FORBIDDEN_CTRL_BIDI_RE.test(text);
}

function cleanStr(value: unknown, fallback = "", multiline = false): string {
  return sanitizeUiText(asString(value, fallback), { multiline });
}

function cleanOptStr(value: unknown, multiline = false): string | null {
  const raw = asOptString(value);
  if (raw === null) {
    return null;
  }
  const cleaned = sanitizeUiText(raw, { multiline }).trim();
  return cleaned ? cleaned : null;
}

function cleanStrArray(value: unknown, multiline = false): string[] {
  return asStringArray(value).map((item) => sanitizeUiText(item, { multiline }));
}

function validPdfUri(value: unknown): string | null {
  return validConfinedFileUri(value, ".pdf");
}

function validDocxUri(value: unknown): string | null {
  return validConfinedFileUri(value, ".docx");
}

function validConfinedFileUri(value: unknown, ext: ".pdf" | ".docx"): string | null {
  if (typeof value !== "string" || !value.startsWith("file:///")) {
    return null;
  }
  if (value.includes("\\") || value.includes("?") || value.includes("#") || value.includes("%25")) {
    return null;
  }
  if (hasForbiddenControlOrBidi(value)) {
    return null;
  }
  let decoded: string;
  try {
    decoded = decodeURIComponent(value.slice(7));
  } catch {
    return null;
  }
  if (
    !decoded.startsWith("/") ||
    decoded.startsWith("//") ||
    decoded.includes("\\") ||
    hasForbiddenControlOrBidi(decoded)
  ) {
    return null;
  }
  const segments = decoded.split("/");
  if (segments.some((seg) => seg === ".." || (seg.length > 0 && seg.startsWith(".")))) {
    return null;
  }
  const filename = segments[segments.length - 1];
  const lower = filename.toLowerCase();
  if (!filename || lower === ext || !lower.endsWith(ext)) {
    return null;
  }
  return value;
}

function asTone(value: unknown): ActivityTone {
  return value === "ok" || value === "info" || value === "warn" || value === "danger"
    ? value
    : "neutral";
}

function asRoleId(value: unknown): "you" | "writer" | "fact_check" | "reviewer" {
  return value === "you" || value === "writer" || value === "fact_check" || value === "reviewer"
    ? value
    : "writer";
}

function asFlowNodeId(value: unknown): FlowNodeId {
  return value === "you" ||
    value === "writer" ||
    value === "fact_check" ||
    value === "reviewer" ||
    value === "final"
    ? value
    : "writer";
}

function parseActivityDeliverables(raw: unknown): ActivityDeliverable[] {
  if (!Array.isArray(raw)) {
    return [];
  }
  const out: ActivityDeliverable[] = [];
  for (const entry of raw) {
    if (!isRecord(entry)) {
      continue;
    }
    const filename = cleanStr(entry.filename).trim();
    if (!filename) {
      continue;
    }
    out.push({
      key: asString(entry.key),
      label: cleanStr(entry.label, "Word file (.docx)"),
      filename,
      file_uri: validDocxUri(entry.file_uri),
    });
  }
  return out;
}

function parseActivityPayload(raw: unknown): ActivityViewPayload | null {
  if (!isRecord(raw)) {
    return null;
  }
  const roles: ActivityRoleSummary[] = Array.isArray(raw.roles)
    ? raw.roles.filter(isRecord).map((r) => ({
        role_id: asRoleId(r.role_id),
        label: cleanStr(r.label),
        description: cleanStr(r.description, "", true),
        badge: cleanStr(r.badge),
        status_label: cleanStr(r.status_label),
        tone: asTone(r.tone),
        step_count: parseNonNegInt(r.step_count),
      }))
    : [];

  const flow_edges: ActivityFlowEdge[] = Array.isArray(raw.flow_edges)
    ? raw.flow_edges.filter(isRecord).map((e) => ({
        edge_id: asString(e.edge_id),
        from_node: asFlowNodeId(e.from_node),
        to_node: asFlowNodeId(e.to_node),
        label: cleanStr(e.label),
        tone: asTone(e.tone),
        active: asBool(e.active),
        event_ids: asStringArray(e.event_ids),
      }))
    : [];

  const events: ActivityTimelineEvent[] = Array.isArray(raw.events)
    ? raw.events.filter(isRecord).map((ev) => ({
        event_id: asString(ev.event_id),
        kind: asString(ev.kind),
        sender_role: asRoleId(ev.sender_role),
        recipient_role: asFlowNodeId(ev.recipient_role),
        sender_label: cleanStr(ev.sender_label),
        recipient_label: cleanStr(ev.recipient_label),
        title: cleanStr(ev.title),
        summary: cleanStr(ev.summary, "", true),
        timestamp: cleanStr(ev.timestamp),
        round_label: cleanStr(ev.round_label),
        review_round:
          typeof ev.review_round === "number" && Number.isInteger(ev.review_round)
            ? ev.review_round
            : null,
        status_label: cleanStr(ev.status_label),
        tone: asTone(ev.tone),
        draft_match_label: cleanStr(ev.draft_match_label),
        draft_is_current: asBool(ev.draft_is_current),
        updated_sections: cleanStrArray(ev.updated_sections),
        examiner_summary: cleanStr(ev.examiner_summary, "", true),
        requested_changes: Array.isArray(ev.requested_changes)
          ? ev.requested_changes.filter(isRecord).map((c) => ({
              section_label: cleanStr(c.section_label),
              reason: cleanStr(c.reason, "", true),
              excerpt: cleanStr(c.excerpt, "", true),
              suggested_action: cleanStr(c.suggested_action, "", true),
              severity: c.severity === "advisory" ? "advisory" : "blocker",
            }))
          : [],
        claim_checks: Array.isArray(ev.claim_checks)
          ? ev.claim_checks.filter(isRecord).map((c) => ({
              section_label: cleanStr(c.section_label),
              source_id: cleanStr(c.source_id),
              status_label:
                c.status_label === "Needs revision"
                  ? "Needs revision"
                  : c.status_label === "Advisory"
                    ? "Advisory"
                    : "Supported",
              essay_claim: cleanStr(c.essay_claim, "", true),
              source_says: cleanStr(c.source_says, "", true),
              suggested_fix: cleanStr(c.suggested_fix, "", true),
              severity: c.severity === "blocker" ? "blocker" : "advisory",
            }))
          : [],
        fact_check_items: cleanStrArray(ev.fact_check_items, true),
        deliverables: parseActivityDeliverables(ev.deliverables),
      }))
    : [];

  const rawReadiness = isRecord(raw.readiness) ? raw.readiness : {};
  const readiness: FinalWordReadiness = {
    is_ready: asBool(rawReadiness.is_ready),
    headline: cleanStr(rawReadiness.headline, "Not ready yet"),
    detail: cleanStr(rawReadiness.detail, "", true),
    status_label: cleanStr(rawReadiness.status_label, "Not started"),
    tone: asTone(rawReadiness.tone),
    deliverables: parseActivityDeliverables(rawReadiness.deliverables),
  };

  return {
    schema_version: asInt(raw.schema_version, 1),
    ui_language: asString(raw.ui_language, "en"),
    roles,
    flow_edges,
    events,
    readiness,
    latest_draft_number:
      typeof raw.latest_draft_number === "number" && Number.isInteger(raw.latest_draft_number)
        ? raw.latest_draft_number
        : null,
    review_round_count: parseNonNegInt(raw.review_round_count),
    empty_reason: cleanOptStr(raw.empty_reason),
    decision_checks: parseDecisionChecks(raw.decision_checks),
  };
}

const MAX_CHECK_ITEMS = 40;
const MAX_CHECK_PILLS = 8;
const MAX_CHECK_COUNT = 10_000;

const CHECK_STAGE_TITLES: Record<"plan_check" | "claim_check" | "pdf_page_check", string> = {
  plan_check: "Plan check",
  claim_check: "Claim check",
  pdf_page_check: "PDF page check",
};

const PLAN_CHECK_LABELS: Record<string, { label: string; tone: ActivityTone }> = {
  supports_claim: { label: "Supported", tone: "ok" },
  partial_or_weak: { label: "Partial match", tone: "warn" },
  weak_or_tangential: { label: "Partial match", tone: "warn" },
  not_addressed: { label: "Not covered", tone: "warn" },
  contradicts_claim: { label: "Contradicts paper", tone: "danger" },
  Supported: { label: "Supported", tone: "ok" },
  "Partial match": { label: "Partial match", tone: "warn" },
  "Not covered": { label: "Not covered", tone: "warn" },
  "Contradicts paper": { label: "Contradicts paper", tone: "danger" },
};

const DRAFT_CHECK_LABELS: Record<string, { label: string; tone: ActivityTone }> = {
  supported: { label: "Supported", tone: "ok" },
  overclaims: { label: "Goes further than paper", tone: "warn" },
  contradicted: { label: "Contradicts paper", tone: "danger" },
  not_addressed: { label: "Not covered", tone: "warn" },
  uncertain: { label: "Needs a closer look", tone: "neutral" },
  Supported: { label: "Supported", tone: "ok" },
  "Goes further than paper": { label: "Goes further than paper", tone: "warn" },
  "Contradicts paper": { label: "Contradicts paper", tone: "danger" },
  "Not covered": { label: "Not covered", tone: "warn" },
  "Needs a closer look": { label: "Needs a closer look", tone: "neutral" },
};

function parseCappedPosInt(raw: unknown): number | null {
  return typeof raw === "number" && Number.isInteger(raw) && raw > 0
    ? Math.min(raw, MAX_CHECK_COUNT)
    : null;
}

function parseCappedNonNegInt(raw: unknown): number | null {
  return typeof raw === "number" && Number.isInteger(raw) && raw >= 0
    ? Math.min(raw, MAX_CHECK_COUNT)
    : null;
}

function canonicalCheckLabel(
  raw: unknown,
  stageId: "plan_check" | "claim_check" | "pdf_page_check",
): { label: string; tone: ActivityTone } | null {
  if (typeof raw !== "string") {
    return null;
  }
  const key = raw.trim();
  const table = stageId === "plan_check" ? PLAN_CHECK_LABELS : DRAFT_CHECK_LABELS;
  if (!Object.prototype.hasOwnProperty.call(table, key)) {
    return null;
  }
  return table[key];
}

function parseCheckStage(
  raw: unknown,
  stageId: "plan_check" | "claim_check" | "pdf_page_check",
): DecisionCheckStageSummary | null {
  if (!isRecord(raw)) {
    return null;
  }
  const pills: DecisionCheckPill[] = [];
  if (Array.isArray(raw.pills)) {
    for (const p of raw.pills) {
      if (pills.length >= MAX_CHECK_PILLS) {
        break;
      }
      if (!isRecord(p)) {
        continue;
      }
      const canon = canonicalCheckLabel(p.label, stageId);
      const count = parseCappedPosInt(p.count);
      if (!canon || count === null) {
        continue;
      }
      pills.push({ label: canon.label, count, tone: canon.tone });
    }
  }
  const items: DecisionCheckItem[] = [];
  if (Array.isArray(raw.items)) {
    for (const it of raw.items) {
      if (items.length >= MAX_CHECK_ITEMS) {
        break;
      }
      if (!isRecord(it)) {
        continue;
      }
      const canon = canonicalCheckLabel(it.status_label, stageId);
      if (!canon) {
        continue;
      }
      items.push({
        status_label: canon.label,
        tone: canon.tone,
        source_label: cleanStr(it.source_label).trim(),
        claim_text: cleanStr(it.claim_text, "", true).trim(),
        source_quote: cleanStr(it.source_quote, "", true).trim(),
        section_label: cleanStr(it.section_label).trim(),
      });
    }
  }
  if (pills.length === 0 && items.length === 0) {
    return null;
  }
  const checked_count = parseCappedPosInt(raw.checked_count);
  const issueCountRaw = parseCappedNonNegInt(raw.issue_count);
  return {
    stage_id: stageId,
    title: CHECK_STAGE_TITLES[stageId],
    checked_count,
    issue_count: issueCountRaw ?? 0,
    pills,
    items,
  };
}

function parseDecisionChecks(raw: unknown): DecisionChecksSummary | null {
  if (!isRecord(raw)) {
    return null;
  }
  const papers_ranked = parseCappedPosInt(raw.papers_ranked);
  const plan_check = parseCheckStage(raw.plan_check, "plan_check");
  const claim_check = parseCheckStage(raw.claim_check, "claim_check");
  const pdf_page_check = parseCheckStage(raw.pdf_page_check, "pdf_page_check");
  const hasBackup = typeof raw.used_local_backup === "boolean";
  const verifiedPdf = parseCappedNonNegInt(raw.verified_pdf_count);
  const cited = parseCappedNonNegInt(raw.cited_count);
  const quotes = parseCappedNonNegInt(raw.quote_count);
  const missingPdf = parseCappedNonNegInt(raw.missing_pdf_count);
  const retracted = parseCappedNonNegInt(raw.retracted_count);
  if (
    papers_ranked === null &&
    plan_check === null &&
    claim_check === null &&
    pdf_page_check === null &&
    !hasBackup &&
    verifiedPdf === null &&
    cited === null &&
    quotes === null &&
    missingPdf === null &&
    retracted === null
  ) {
    return null;
  }
  return {
    papers_ranked,
    plan_check,
    claim_check,
    pdf_page_check,
    used_local_backup: raw.used_local_backup === true,
    verified_pdf_count: verifiedPdf ?? 0,
    cited_count: cited ?? 0,
    quote_count: quotes ?? 0,
    missing_pdf_count: missingPdf ?? 0,
    retracted_count: retracted ?? 0,
  };
}

function buildCheckStageRow(
  stage: DecisionCheckStageSummary,
  options: {
    essayId: string | null;
    showSummaryLabel: string;
    hideSummaryLabel: string;
    claimPrefix: string;
    showPaperQuote: boolean;
    autoOpen: boolean;
  },
): HTMLElement {
  const row = el("div", "check-row");
  const head = el("div", "check-row-head");
  const titleGroup = el("div", "check-row-title-group");
  titleGroup.appendChild(
    el("span", "check-row-title", localizeCheckStageTitle(currentLang, stage.stage_id)),
  );
  titleGroup.appendChild(el("span", "pill pill-planned", t(currentLang, "badge.secondCheck")));
  head.appendChild(titleGroup);

  const pillsWrap = el("div", "detail-badges");
  for (const p of stage.pills) {
    pillsWrap.appendChild(
      el("span", tonePillClass(p.tone), `${p.count} ${localizeCheckLabel(currentLang, p.label)}`),
    );
  }
  head.appendChild(pillsWrap);
  row.appendChild(head);

  if (stage.items.length > 0) {
    const details = el("details", "disclosure");
    const openKey = `${options.essayId ?? ""}:${stage.stage_id}`;
    const focusKey = `check-stage:${stage.stage_id}`;
    const savedOpen = checkStageOpenByEssay.get(openKey);
    const shouldOpen = savedOpen !== undefined ? savedOpen : options.autoOpen;
    if (shouldOpen) {
      details.open = true;
    }
    const summary = el(
      "summary",
      "details-summary",
      shouldOpen ? options.hideSummaryLabel : options.showSummaryLabel,
    );
    summary.dataset.focusKey = focusKey;
    summary.addEventListener("click", () => {
      pendingFocusKey = focusKey;
    });
    summary.addEventListener("focus", () => {
      pendingFocusKey = focusKey;
    });
    details.addEventListener("toggle", () => {
      checkStageOpenByEssay.set(openKey, details.open);
      summary.textContent = details.open ? options.hideSummaryLabel : options.showSummaryLabel;
    });
    details.appendChild(summary);
    const list = el("div", "check-items-list");
    for (const item of stage.items) {
      const card = el("div", "check-item-card");
      const itemHead = el("div", "detail-badges");
      itemHead.appendChild(
        el("span", tonePillClass(item.tone), localizeCheckLabel(currentLang, item.status_label)),
      );
      if (item.source_label) {
        itemHead.appendChild(el("span", "pill pill-unused", item.source_label));
      }
      if (item.section_label) {
        itemHead.appendChild(el("span", "bullet-meta", item.section_label));
      }
      card.appendChild(itemHead);
      if (item.claim_text) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", `${options.claimPrefix} `));
        p.appendChild(document.createTextNode(item.claim_text));
        card.appendChild(p);
      }
      if (options.showPaperQuote && item.source_quote) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", `${t(currentLang, "card.paperSays")} `));
        p.appendChild(document.createTextNode(item.source_quote));
        card.appendChild(p);
      }
      list.appendChild(card);
    }
    details.appendChild(list);
    row.appendChild(details);
  }
  return row;
}

function buildFactCheckScorecard(
  payload: SourcesViewPayload,
  checks: DecisionChecksSummary | null,
  decisionAi: DecisionAiSummary,
): HTMLElement {
  const wrap = el("div", "check-scorecard");

  const pdfCount = checks
    ? checks.verified_pdf_count
    : payload.sources.filter((s) => s.pdf_file_uri !== null).length;
  const citedCount = checks ? checks.cited_count : payload.counts.cited;
  const quoteCount = checks
    ? checks.quote_count
    : payload.sources.reduce((sum, s) => sum + s.quotes.length, 0);
  const missingPdfCount = checks ? checks.missing_pdf_count : payload.counts.missing_pdf;
  const retractedCount = checks ? checks.retracted_count : payload.counts.retracted;

  // Row 1: PDF & citations (No AI)
  const pdfRow = el("div", "check-row");
  const pdfHead = el("div", "check-row-head");
  const pdfTitle = el("div", "check-row-title-group");
  pdfTitle.appendChild(el("span", "check-row-title", t(currentLang, "score.pdfAndCitations")));
  pdfTitle.appendChild(el("span", "pill pill-unused", t(currentLang, "badge.noAi")));
  pdfHead.appendChild(pdfTitle);
  const pdfPills = el("div", "detail-badges");
  pdfPills.appendChild(el("span", "pill pill-unused", fmtScoreStat(currentLang, "pdfs", pdfCount)));
  pdfPills.appendChild(
    el("span", "pill pill-unused", fmtScoreStat(currentLang, "cited", citedCount)),
  );
  pdfPills.appendChild(
    el("span", "pill pill-unused", fmtScoreStat(currentLang, "quotes", quoteCount)),
  );
  if (missingPdfCount > 0) {
    pdfPills.appendChild(
      el("span", "pill pill-warning", fmtScoreStat(currentLang, "missingPdf", missingPdfCount)),
    );
  }
  if (retractedCount > 0) {
    pdfPills.appendChild(
      el("span", "pill pill-danger", fmtScoreStat(currentLang, "retracted", retractedCount)),
    );
  }
  pdfHead.appendChild(pdfPills);
  pdfRow.appendChild(pdfHead);
  wrap.appendChild(pdfRow);

  // Row 2: Source ranking (only if ran)
  const rankedRan = (checks?.papers_ranked ?? null) !== null || decisionAi.sourceRankingRan;
  if (rankedRan) {
    const rankRow = el("div", "check-row");
    const rankHead = el("div", "check-row-head");
    const rankTitle = el("div", "check-row-title-group");
    rankTitle.appendChild(el("span", "check-row-title", t(currentLang, "score.sourceRanking")));
    rankTitle.appendChild(el("span", "pill pill-planned", t(currentLang, "badge.secondCheck")));
    rankHead.appendChild(rankTitle);
    const rankPills = el("div", "detail-badges");
    const count = checks?.papers_ranked ?? null;
    rankPills.appendChild(
      el(
        "span",
        "pill pill-cited",
        count !== null
          ? fmtScoreStat(currentLang, "papersRanked", count)
          : t(currentLang, "score.papersRankedFallback"),
      ),
    );
    rankHead.appendChild(rankPills);
    rankRow.appendChild(rankHead);
    wrap.appendChild(rankRow);
  }

  // Row 3: Plan check (only if ran)
  if (checks?.plan_check) {
    const n = checks.plan_check.items.length;
    wrap.appendChild(
      buildCheckStageRow(checks.plan_check, {
        essayId: payload.active_essay_id,
        showSummaryLabel: fmtShowCheckedItems(currentLang, "plan_check", n),
        hideSummaryLabel: fmtHideCheckedItems(currentLang, "plan_check", n),
        claimPrefix: t(currentLang, "card.plannedClaim"),
        showPaperQuote: true,
        autoOpen: false,
      }),
    );
  }

  // Row 4: Claim check (detailed stage, or legacy aggregated source verdicts)
  if (checks?.claim_check) {
    const n = checks.claim_check.items.length;
    wrap.appendChild(
      buildCheckStageRow(checks.claim_check, {
        essayId: payload.active_essay_id,
        showSummaryLabel: fmtShowCheckedItems(currentLang, "claim_check", n),
        hideSummaryLabel: fmtHideCheckedItems(currentLang, "claim_check", n),
        claimPrefix: t(currentLang, "card.inYourDraft"),
        showPaperQuote: true,
        autoOpen: checks.claim_check.issue_count > 0,
      }),
    );
  } else if (decisionAi.legacyClaimPills.length > 0) {
    const legacyRow = el("div", "check-row");
    const legacyHead = el("div", "check-row-head");
    const legacyTitle = el("div", "check-row-title-group");
    legacyTitle.appendChild(
      el("span", "check-row-title", localizeCheckStageTitle(currentLang, "claim_check")),
    );
    legacyTitle.appendChild(el("span", "pill pill-planned", t(currentLang, "badge.secondCheck")));
    legacyHead.appendChild(legacyTitle);
    const legacyPills = el("div", "detail-badges");
    for (const p of decisionAi.legacyClaimPills) {
      legacyPills.appendChild(
        el("span", tonePillClass(p.tone), `${p.count} ${localizeCheckLabel(currentLang, p.label)}`),
      );
    }
    legacyHead.appendChild(legacyPills);
    legacyRow.appendChild(legacyHead);
    wrap.appendChild(legacyRow);
  }

  // Row 5: PDF page check (only if ran)
  if (checks?.pdf_page_check) {
    const n = checks.pdf_page_check.items.length;
    wrap.appendChild(
      buildCheckStageRow(checks.pdf_page_check, {
        essayId: payload.active_essay_id,
        showSummaryLabel: fmtShowCheckedItems(currentLang, "pdf_page_check", n),
        hideSummaryLabel: fmtHideCheckedItems(currentLang, "pdf_page_check", n),
        claimPrefix: t(currentLang, "card.inYourDraft"),
        showPaperQuote: false,
        autoOpen: false,
      }),
    );
  }

  if (checks?.used_local_backup || decisionAi.usedLocalBackup) {
    const backupRow = el("div", "detail-badges");
    backupRow.appendChild(el("span", "pill pill-unused", t(currentLang, "badge.localBackupUsed")));
    wrap.appendChild(backupRow);
  }

  return wrap;
}

function parseNonNegInt(value: unknown): number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0 ? value : 0;
}

function parseDecisionVerdicts(raw: unknown): SourceDecisionVerdicts | null {
  if (!isRecord(raw)) {
    return null;
  }
  const fields = ["supported", "overclaims", "contradicted", "not_addressed", "uncertain"] as const;
  for (const key of fields) {
    const val = raw[key];
    if (typeof val === "number" && !Number.isInteger(val)) {
      return null;
    }
  }
  const supported = parseNonNegInt(raw.supported);
  const overclaims = parseNonNegInt(raw.overclaims);
  const contradicted = parseNonNegInt(raw.contradicted);
  const not_addressed = parseNonNegInt(raw.not_addressed);
  const uncertain = parseNonNegInt(raw.uncertain);
  const total = supported + overclaims + contradicted + not_addressed + uncertain;
  if (total === 0) {
    return null;
  }
  return { supported, overclaims, contradicted, not_addressed, uncertain, total };
}

function parsePayload(raw: unknown): SourcesViewPayload | null {
  let candidate: unknown = raw;
  if (isRecord(raw) && !Array.isArray(raw.sources) && isRecord(raw.data)) {
    if (raw.ok === false) {
      return null;
    }
    candidate = raw.data;
  }
  if (
    !isRecord(candidate) ||
    !Array.isArray(candidate.sources) ||
    !Array.isArray(candidate.projects)
  ) {
    return null;
  }
  const projects: EssayProjectOption[] = [];
  for (const entry of candidate.projects) {
    if (!isRecord(entry) || typeof entry.essay_id !== "string") {
      continue;
    }
    projects.push({
      essay_id: entry.essay_id,
      module: cleanStr(entry.module),
      title: cleanStr(entry.title),
      phase: cleanStr(entry.phase),
      version_archived: asBool(entry.version_archived),
      status_label: cleanStr(entry.status_label),
      read_only: asBool(entry.read_only),
    });
  }

  const sources: SourceCardView[] = [];
  for (const entry of candidate.sources) {
    if (!isRecord(entry) || typeof entry.source_id !== "string") {
      continue;
    }
    const statusRaw = entry.status;
    const status: SourceStatus =
      statusRaw === "cited" || statusRaw === "planned" ? statusRaw : "unused";

    const planned_claims: SourceUsageClaim[] = Array.isArray(entry.planned_claims)
      ? entry.planned_claims.filter(isRecord).map((c) => ({
          claim_id: asString(c.claim_id),
          section_id: asString(c.section_id),
          section_heading: cleanStr(c.section_heading),
          rhetorical_move: cleanStr(c.rhetorical_move),
          claim_text: cleanStr(c.claim_text, "", true),
          page: cleanOptStr(c.page),
          quote_or_fact: cleanStr(c.quote_or_fact, "", true),
        }))
      : [];

    const draft_sections: SourceUsageSection[] = Array.isArray(entry.draft_sections)
      ? entry.draft_sections.filter(isRecord).map((s) => ({
          section_id: asString(s.section_id),
          heading: cleanStr(s.heading),
          pages: cleanStrArray(s.pages),
          citation_count: asInt(s.citation_count),
        }))
      : [];

    const draft_citations: SourceDraftCitation[] = Array.isArray(entry.draft_citations)
      ? entry.draft_citations
          .filter((c): c is Record<string, unknown> => isRecord(c) && typeof c.text === "string")
          .map((c) => ({
            section_id: asString(c.section_id),
            section_heading: cleanStr(c.section_heading),
            sentence_id: asOptString(c.sentence_id),
            text: cleanStr(c.text, "", true),
            page: cleanOptStr(c.page),
            kind: c.kind === "visual" ? "visual" : "sentence",
            backing_quote: cleanStr(c.backing_quote, "", true).trim(),
            backing_page: cleanOptStr(c.backing_page),
          }))
      : [];

    const verStatusRaw = entry.verification_status;
    const verification_status: SourceVerificationStatus | null =
      verStatusRaw === "reviewed_supported" ||
      verStatusRaw === "review_no_flags" ||
      verStatusRaw === "review_flagged" ||
      verStatusRaw === "review_outdated" ||
      verStatusRaw === "unreviewed"
        ? verStatusRaw
        : null;

    const review_notes: SourceReviewNote[] = Array.isArray(entry.review_notes)
      ? entry.review_notes.filter(isRecord).map((n) => ({
          section_id: asString(n.section_id),
          sentence_id: asOptString(n.sentence_id),
          severity: cleanStr(n.severity, "advisory"),
          essay_claim: cleanStr(n.essay_claim, "", true),
          source_says: cleanStr(n.source_says, "", true),
          suggested_fix: cleanStr(n.suggested_fix, "", true),
        }))
      : [];

    sources.push({
      source_id: entry.source_id,
      status,
      retracted: asBool(entry.retracted),
      missing_pdf: asBool(entry.missing_pdf),
      pdf_file_uri: validPdfUri(entry.pdf_file_uri),
      title: cleanStr(entry.title),
      authors: cleanStrArray(entry.authors),
      year: cleanStr(entry.year),
      short_citation: cleanStr(entry.short_citation, entry.source_id),
      doi: cleanOptStr(entry.doi),
      journal: cleanOptStr(entry.journal),
      locator: cleanStr(entry.locator),
      formatted_reference: cleanStr(entry.formatted_reference),
      key_findings: cleanStrArray(entry.key_findings, true),
      planned_claims,
      draft_sections,
      draft_citations,
      review_notes,
      verification_status,
      decision_verdicts: parseDecisionVerdicts(entry.decision_verdicts),
      translated_title: cleanStr(entry.translated_title).trim(),
      summary_localized: cleanStr(entry.summary_localized, "", true).trim(),
      quotes: cleanStrArray(entry.quotes, true),
      printed_pages: cleanStrArray(entry.printed_pages),
    });
  }

  const rawCounts = isRecord(candidate.counts) ? candidate.counts : {};
  const counts: SourcesCounts = {
    total: asInt(rawCounts.total, sources.length),
    cited: asInt(
      rawCounts.cited,
      sources.filter((s) => s.status === "cited").length,
    ),
    planned: asInt(
      rawCounts.planned,
      sources.filter((s) => s.status === "planned").length,
    ),
    unused: asInt(
      rawCounts.unused,
      sources.filter((s) => s.status === "unused").length,
    ),
    retracted: asInt(
      rawCounts.retracted,
      sources.filter((s) => s.retracted).length,
    ),
    missing_pdf: asInt(
      rawCounts.missing_pdf,
      sources.filter((s) => s.missing_pdf).length,
    ),
  };

  const rawAudit = isRecord(candidate.decision_ai_audit) ? candidate.decision_ai_audit : null;
  let decision_ai_audit: DecisionAuditSummary | null = null;
  if (rawAudit) {
    const allowedStages = new Set([
      "claim_audit_text",
      "claim_audit_visual",
      "plan_audit",
      "discovery_rerank",
    ]);
    const lanes: DecisionAuditLane[] = Array.isArray(rawAudit.lanes)
      ? rawAudit.lanes
          .filter(
            (l): l is Record<string, unknown> =>
              isRecord(l) &&
              typeof l.stage === "string" &&
              allowedStages.has(l.stage) &&
              typeof l.provider === "string" &&
              l.provider.trim().length > 0 &&
              typeof l.model === "string" &&
              l.model.trim().length > 0,
          )
          .map((l) => ({
            stage: asString(l.stage),
            provider: cleanStr(l.provider).trim(),
            model: cleanStr(l.model).trim(),
            prompt_version: cleanStr(l.prompt_version).trim(),
          }))
      : [];
    const fallback_hop_count = Math.max(0, asInt(rawAudit.fallback_hop_count, 0));
    const fallback_to_local_count = Math.max(0, asInt(rawAudit.fallback_to_local_count, 0));
    if (lanes.length > 0 || fallback_hop_count > 0) {
      decision_ai_audit = { lanes, fallback_hop_count, fallback_to_local_count };
    }
  }

  const rawRev = candidate.manuscript_revision;
  const manuscript_revision =
    typeof rawRev === "number" && Number.isInteger(rawRev) && rawRev >= 0 ? rawRev : null;

  const parsedActivity = parseActivityPayload(candidate.activity);
  const resolvedLang = normalizeUiLang(candidate.ui_language ?? parsedActivity?.ui_language);
  const rawTrashScope = asString(candidate.trash_scope).trim();
  const trashScopeCandidate: TrashScope =
    rawTrashScope === "module" || rawTrashScope === "version" ? rawTrashScope : "";
  const rawTrashSha = asString(candidate.trash_state_sha256).trim().toLowerCase();
  const trashShaCandidate = /^[0-9a-f]{64}$/.test(rawTrashSha) ? rawTrashSha : "";
  const can_trash_archived =
    asBool(candidate.can_trash_archived) && Boolean(trashScopeCandidate && trashShaCandidate);

  return {
    schema_version: asInt(candidate.schema_version, 1),
    ui_language: resolvedLang,
    active_essay_id: asOptString(candidate.active_essay_id),
    essay_title: cleanStr(candidate.essay_title),
    essay_question: cleanStr(candidate.essay_question),
    phase: cleanStr(candidate.phase),
    referencing_style: cleanStr(candidate.referencing_style),
    referencing_style_label: cleanStr(candidate.referencing_style_label),
    read_only: asBool(candidate.read_only),
    can_trash_archived,
    trash_scope: can_trash_archived ? trashScopeCandidate : "",
    trash_state_sha256: can_trash_archived ? trashShaCandidate : "",
    review_passed: typeof candidate.review_passed === "boolean" ? candidate.review_passed : null,
    review_is_current: asBool(candidate.review_is_current),
    projects,
    counts,
    sources,
    empty_reason: cleanOptStr(candidate.empty_reason),
    manuscript_revision,
    manuscript_sha_short: asString(candidate.manuscript_sha_short).trim(),
    review_sha_short: asString(candidate.review_sha_short).trim(),
    decision_ai_audit,
    activity: parsedActivity,
  };
}

function createChevron(className: string, size: number, strokeWidth: number): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", className);
  svg.setAttribute("width", String(size));
  svg.setAttribute("height", String(size));
  svg.setAttribute("viewBox", "0 0 16 16");
  svg.setAttribute("fill", "none");
  svg.setAttribute("aria-hidden", "true");
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", "M4 6l4 4 4-4");
  path.setAttribute("stroke", "currentColor");
  path.setAttribute("stroke-width", String(strokeWidth));
  path.setAttribute("stroke-linecap", "round");
  path.setAttribute("stroke-linejoin", "round");
  svg.appendChild(path);
  return svg;
}

function buildVerificationTooltip(
  card: SourceCardView,
  _payload: SourcesViewPayload,
): string {
  const status = card.verification_status ?? "unreviewed";
  const hasSecondCheck = Boolean(card.decision_verdicts && card.decision_verdicts.total > 0);
  return fmtVerifyTooltip(currentLang, status, card.source_id, hasSecondCheck);
}

function buildProofPanel(
  panelId: string,
  card: SourceCardView,
  payload: SourcesViewPayload,
): HTMLElement {
  const panel = el("div", "proof-panel");
  panel.id = panelId;
  panel.setAttribute("role", "region");
  panel.setAttribute("aria-label", fmtCheckSummaryAria(currentLang, card.source_id));
  const innerCard = el("div", "proof-panel-card");
  const list = el("ul", "proof-checklist");

  const addItem = (kind: "ok" | "warn" | "danger" | "neutral", text: string): void => {
    const li = el("li", "proof-check-item");
    const glyph = kind === "ok" ? "✓" : kind === "neutral" ? "•" : "!";
    const icon = el("span", `proof-icon proof-icon-${kind}`, glyph);
    icon.setAttribute("aria-hidden", "true");
    li.appendChild(icon);
    li.appendChild(el("span", "proof-check-text", text));
    list.appendChild(li);
  };

  // 1. Explicit Reviewer (AI) status line(s)
  const noteCount = card.review_notes.length;
  const hasBlocker = card.review_notes.some((n) => n.severity === "blocker");
  const wordingIssueText = fmtWordingIssues(currentLang, noteCount);
  if (payload.review_passed === null) {
    if (noteCount > 0) {
      addItem(hasBlocker ? "danger" : "warn", wordingIssueText);
    } else {
      addItem("neutral", t(currentLang, "proof.revNotReviewed"));
    }
  } else if (!payload.review_is_current) {
    addItem("warn", t(currentLang, "proof.revDraftChanged"));
    if (noteCount > 0) {
      addItem(hasBlocker ? "danger" : "warn", wordingIssueText);
    }
  } else if (noteCount > 0) {
    addItem(hasBlocker ? "danger" : "warn", wordingIssueText);
  } else {
    addItem("ok", t(currentLang, "proof.revNoIssues"));
  }

  // 2. Explicit second AI check verdict line(s) — only when tied to the current draft
  const verdicts = card.decision_verdicts;
  if (verdicts && verdicts.total > 0) {
    if (verdicts.contradicted > 0) {
      addItem("danger", fmtSecondCheckConflict(currentLang, verdicts.contradicted));
    }
    if (verdicts.overclaims > 0) {
      addItem("warn", fmtSecondCheckOverclaim(currentLang, verdicts.overclaims));
    }
    if (verdicts.not_addressed > 0) {
      addItem("warn", fmtSecondCheckNotCovered(currentLang, verdicts.not_addressed));
    }
    if (verdicts.uncertain > 0) {
      addItem("neutral", fmtSecondCheckUncertain(currentLang, verdicts.uncertain));
    }
    if (
      verdicts.contradicted === 0 &&
      verdicts.overclaims === 0 &&
      verdicts.not_addressed === 0 &&
      verdicts.uncertain === 0 &&
      verdicts.supported > 0
    ) {
      addItem("ok", fmtSecondCheckSupported(currentLang, verdicts.supported, verdicts.total));
    }
  }

  innerCard.appendChild(list);
  panel.appendChild(innerCard);
  return panel;
}

function alignProofPanel(wrap: HTMLElement, panel: HTMLElement): void {
  const rect = wrap.getBoundingClientRect();
  const panelWidth = Math.min(265, Math.max(0, window.innerWidth - 56));
  const wouldClipLeft = rect.right - panelWidth < 8;
  const fitsLeftAligned = rect.left + panelWidth <= window.innerWidth - 8;
  panel.classList.toggle(
    "proof-panel-align-left",
    wouldClipLeft && (fitsLeftAligned || rect.left < window.innerWidth - rect.right),
  );
}

function unpinAllProofPanels(exceptWrap?: HTMLElement): void {
  const pinned = document.querySelectorAll('.verify-proof-wrap[data-pinned="true"]');
  for (const node of pinned) {
    if (exceptWrap && node === exceptWrap) {
      continue;
    }
    if (node instanceof HTMLElement) {
      delete node.dataset.pinned;
      const btn = node.querySelector(".verify-pill-btn");
      if (btn) {
        btn.setAttribute("aria-expanded", "false");
      }
    }
  }
}

function buildVerificationControl(
  card: SourceCardView,
  payload: SourcesViewPayload,
): HTMLElement | null {
  const status = card.verification_status;
  if (!status) {
    return null;
  }
  let toneClass = "pill-unused";
  let label = t(currentLang, "badge.notReviewedYet");
  if (status === "reviewed_supported") {
    toneClass = "pill-cited";
    label = t(currentLang, "badge.supported");
  } else if (status === "review_no_flags") {
    toneClass = "pill-no-flags";
    label = t(currentLang, "badge.noIssuesFound");
  } else if (status === "review_flagged") {
    const hasBlocker = card.review_notes.some((n) => n.severity === "blocker");
    toneClass = hasBlocker ? "pill-danger" : "pill-warning";
    label = t(currentLang, "badge.checkClaim");
  } else if (status === "review_outdated") {
    toneClass = "pill-warning";
    label = t(currentLang, "badge.reviewOutdated");
  }

  const safeId = card.source_id.replace(/[^A-Za-z0-9_-]/g, "");
  const panelId = `proof-panel-${safeId || "source"}`;
  const wrap = el("div", "verify-proof-wrap");
  const panel = buildProofPanel(panelId, card, payload);

  const btn = el("button", `pill ${toneClass} verify-pill-btn`);
  btn.type = "button";
  btn.setAttribute("aria-expanded", "false");
  btn.setAttribute("aria-controls", panelId);
  btn.setAttribute("aria-label", `${label} — ${buildVerificationTooltip(card, payload)}`);
  btn.appendChild(document.createTextNode(label));
  btn.appendChild(createChevron("verify-chevron", 12, 1.7));
  wrap.addEventListener("mouseenter", () => {
    alignProofPanel(wrap, panel);
    if (wrap.dataset.dismissed !== "true") {
      btn.setAttribute("aria-expanded", "true");
    }
  });
  wrap.addEventListener("focusin", () => {
    alignProofPanel(wrap, panel);
    if (wrap.dataset.dismissed !== "true") {
      btn.setAttribute("aria-expanded", "true");
    }
  });
  wrap.addEventListener("mouseleave", () => {
    delete wrap.dataset.dismissed;
    if (wrap.dataset.pinned !== "true" && !wrap.contains(document.activeElement)) {
      btn.setAttribute("aria-expanded", "false");
    }
  });
  wrap.addEventListener("focusout", (event) => {
    if (!(event.relatedTarget instanceof Node) || !wrap.contains(event.relatedTarget)) {
      delete wrap.dataset.dismissed;
      if (wrap.dataset.pinned !== "true") {
        let isHovered = false;
        try {
          isHovered = wrap.matches(":hover");
        } catch {
          isHovered = false;
        }
        if (!isHovered) {
          btn.setAttribute("aria-expanded", "false");
        }
      }
    }
  });
  btn.addEventListener("click", (event) => {
    event.stopPropagation();
    delete wrap.dataset.dismissed;
    const isPinned = wrap.dataset.pinned === "true";
    unpinAllProofPanels(wrap);
    if (isPinned) {
      delete wrap.dataset.pinned;
      btn.setAttribute("aria-expanded", "false");
    } else {
      alignProofPanel(wrap, panel);
      wrap.dataset.pinned = "true";
      btn.setAttribute("aria-expanded", "true");
    }
  });
  wrap.appendChild(btn);
  wrap.appendChild(panel);
  return wrap;
}

function buildDraftProofPair(cit: SourceDraftCitation): HTMLElement {
  const pair = el("div", "usage-pair");
  const sectionLabel =
    cit.section_heading || cit.section_id || t(currentLang, "card.sectionFallback");
  pair.appendChild(
    el(
      "div",
      "usage-kicker",
      fmtDraftCitationKicker(currentLang, sectionLabel, cit.page, cit.kind === "visual"),
    ),
  );
  pair.appendChild(el("p", "usage-essay-text", cit.text));
  if (cit.backing_quote) {
    const backing = el("p", "usage-backing");
    backing.appendChild(el("strong", "usage-backing-label", fmtFromPaperLabel(currentLang, cit.backing_page)));
    backing.appendChild(document.createTextNode(`“${cit.backing_quote}”`));
    pair.appendChild(backing);
  }
  return pair;
}

function buildPlannedProofPair(claim: SourceUsageClaim): HTMLElement {
  const pair = el("div", "usage-pair");
  const kickerParts: string[] = [];
  const sectionLabel = claim.section_heading || claim.section_id;
  if (sectionLabel) {
    kickerParts.push(sectionLabel);
  }
  if (claim.rhetorical_move) {
    kickerParts.push(formatMove(claim.rhetorical_move));
  }
  if (claim.page) {
    kickerParts.push(
      currentLang === "en"
        ? `p. ${claim.page}`
        : currentLang === "zh-HK"
          ? `第 ${claim.page} 頁`
          : `第 ${claim.page} 页`,
    );
  }
  if (kickerParts.length > 0) {
    pair.appendChild(el("div", "usage-kicker", kickerParts.join(" · ")));
  }
  pair.appendChild(el("p", "usage-essay-text", claim.claim_text));
  if (claim.quote_or_fact.trim()) {
    const backing = el("p", "usage-backing");
    backing.appendChild(el("strong", "usage-backing-label", fmtFromPaperLabel(currentLang, claim.page)));
    backing.appendChild(document.createTextNode(`“${claim.quote_or_fact.trim()}”`));
    pair.appendChild(backing);
  }
  return pair;
}

function el<K extends keyof HTMLElementTagNameMap>(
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

function setNotice(message: string | null, kind: "warn" | "error" | "ok" = "warn"): void {
  if (!message) {
    noticeBar.hidden = true;
    noticeBar.textContent = "";
    delete noticeBar.dataset.kind;
    return;
  }
  noticeBar.hidden = false;
  noticeBar.dataset.kind = kind;
  noticeBar.textContent = message;
}

function formatPhase(phase: string): string {
  return localizePhase(currentLang, phase);
}

async function copyText(text: string): Promise<boolean> {
  const safeText = sanitizeUiText(text, { multiline: true });
  if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
    try {
      await navigator.clipboard.writeText(safeText);
      return true;
    } catch {
      // Fall through to offscreen textarea copy.
    }
  }
  try {
    const area = document.createElement("textarea");
    area.value = safeText;
    area.setAttribute("readonly", "true");
    area.style.position = "fixed";
    area.style.top = "-9999px";
    area.style.left = "-9999px";
    document.body.appendChild(area);
    try {
      area.select();
      return document.execCommand("copy");
    } finally {
      area.remove();
    }
  } catch {
    return false;
  }
}

function buildAskContextText(card: SourceCardView): string {
  const bodyLines: string[] = [
    `Source @${sanitizeSingleLine(card.source_id, 32)}: ${sanitizeSingleLine(card.short_citation, MAX_ASK_LABEL_CHARS)}`,
    `Title: ${sanitizeSingleLine(card.title, MAX_ASK_FIELD_CHARS)}`,
    `Status: ${STATUS_LABELS[card.status]}${card.retracted ? " (RETRACTED)" : ""}`,
  ];
  if (card.doi) {
    bodyLines.push(`DOI: ${sanitizeSingleLine(card.doi, 200)}`);
  }
  if (card.formatted_reference) {
    bodyLines.push(`Reference: ${sanitizeSingleLine(card.formatted_reference, MAX_ASK_FIELD_CHARS)}`);
  }
  if (card.key_findings.length > 0) {
    bodyLines.push("Key findings:");
    for (const finding of card.key_findings.slice(0, 5)) {
      const cleaned = sanitizeSingleLine(finding, MAX_ASK_FINDING_CHARS);
      if (cleaned) {
        bodyLines.push(`- ${cleaned}`);
      }
    }
  }
  if (card.draft_citations.length > 0) {
    bodyLines.push("Draft citations:");
    for (const cit of card.draft_citations.slice(0, 2)) {
      const label = sanitizeSingleLine(cit.section_heading || cit.section_id, 120);
      const page = cit.page ? ` (p. ${sanitizeSingleLine(cit.page, 40)})` : "";
      const kind = cit.kind === "visual" ? " [visual]" : "";
      const snippet = sanitizeSingleLine(cit.text, 300);
      if (snippet) {
        bodyLines.push(`- ${label}${page}${kind}: ${snippet}`);
      }
    }
  } else if (card.draft_sections.length > 0) {
    bodyLines.push("Cited in sections:");
    for (const sec of card.draft_sections) {
      const label = sanitizeSingleLine(sec.heading || sec.section_id, 200);
      const safePages = sec.pages.map((p) => sanitizeSingleLine(p, 40)).filter(Boolean);
      const pages = safePages.length > 0 ? ` (pp. ${safePages.join(", ")})` : "";
      bodyLines.push(`- ${label}${pages} — ${sec.citation_count} citation(s)`);
    }
  }
  const overhead = UNTRUSTED_FENCE_OPEN.length + UNTRUSTED_FENCE_CLOSE.length + 2;
  const maxBodyLen = Math.max(0, MAX_ASK_TOTAL_CHARS - overhead);
  let body = bodyLines.join("\n");
  if (body.length > maxBodyLen) {
    body = `${body.slice(0, Math.max(0, maxBodyLen - 1))}…`;
  }
  return `${UNTRUSTED_FENCE_OPEN}\n${body}\n${UNTRUSTED_FENCE_CLOSE}`;
}

function statusLabel(status: SourceStatus): string {
  return t(currentLang, `filter.${status}`);
}

interface ModuleProjectGroup {
  module: string;
  displayTitle: string;
  versions: EssayProjectOption[];
  defaultVersion: EssayProjectOption;
  allArchived: boolean;
}

function parseVersionNumber(essayId: string): number | null {
  const match = /-(\d+)$/.exec(essayId.trim());
  if (!match) {
    return null;
  }
  const num = Number.parseInt(match[1], 10);
  return Number.isSafeInteger(num) && num >= 1 ? num : null;
}

function isArchivedProject(project: EssayProjectOption): boolean {
  return Boolean(project.version_archived || project.read_only);
}

function groupProjectsByModule(projects: EssayProjectOption[]): {
  groups: ModuleProjectGroup[];
  activeModules: ModuleProjectGroup[];
  archivedModules: ModuleProjectGroup[];
} {
  const byModule = new Map<string, Array<{ project: EssayProjectOption; index: number }>>();
  const moduleOrder: string[] = [];
  for (let i = 0; i < projects.length; i += 1) {
    const project = projects[i];
    const key = project.module.trim() || project.essay_id;
    let bucket = byModule.get(key);
    if (!bucket) {
      bucket = [];
      byModule.set(key, bucket);
      moduleOrder.push(key);
    }
    bucket.push({ project, index: i });
  }

  const groups: ModuleProjectGroup[] = [];
  const activeModules: ModuleProjectGroup[] = [];
  const archivedModules: ModuleProjectGroup[] = [];

  for (const moduleKey of moduleOrder) {
    const entries = byModule.get(moduleKey) ?? [];
    entries.sort((a, b) => {
      const va = parseVersionNumber(a.project.essay_id);
      const vb = parseVersionNumber(b.project.essay_id);
      if (va !== null && vb !== null && va !== vb) {
        return vb - va;
      }
      if (va !== null && vb === null) {
        return -1;
      }
      if (va === null && vb !== null) {
        return 1;
      }
      return a.index - b.index;
    });
    const versions = entries.map((e) => e.project);
    const allArchived = versions.every(isArchivedProject);
    const defaultVersion = versions.find((v) => !isArchivedProject(v)) ?? versions[0];
    const displayTitle =
      defaultVersion.title.trim() || versions.map((v) => v.title.trim()).find(Boolean) || "";
    const group: ModuleProjectGroup = {
      module: moduleKey,
      displayTitle,
      versions,
      defaultVersion,
      allArchived,
    };
    groups.push(group);
    if (allArchived) {
      archivedModules.push(group);
    } else {
      activeModules.push(group);
    }
  }

  return { groups, activeModules, archivedModules };
}

function appendModuleOption(
  parent: HTMLElement,
  group: ModuleProjectGroup,
  showTitleInOption: boolean,
  activeModuleKey: string,
): void {
  const opt = document.createElement("option");
  opt.value = group.module;
  opt.textContent =
    showTitleInOption && group.displayTitle
      ? `${group.module} — ${group.displayTitle}`
      : group.module;
  if (group.module === activeModuleKey) {
    opt.selected = true;
  }
  parent.appendChild(opt);
}

function renderProjectSelect(payload: SourcesViewPayload | null): void {
  projectSelect.textContent = "";
  versionSelect.textContent = "";
  const projects = payload?.projects ?? [];
  if (projects.length === 0) {
    const opt = document.createElement("option");
    opt.value = "";
    opt.textContent = payload
      ? t(currentLang, "toolbar.noEssays")
      : t(currentLang, "toolbar.loadingEssays");
    projectSelect.appendChild(opt);
    projectSelect.title = "";
    versionSelectWrap.hidden = true;
    versionSelect.title = "";
    syncRefreshBtnDisabled();
    return;
  }

  const { groups, activeModules, archivedModules } = groupProjectsByModule(projects);
  const orderedGroups = [...activeModules, ...archivedModules];
  const desiredEssayId = selectedEssayId ?? payload?.active_essay_id ?? null;
  const activeGroup =
    orderedGroups.find((g) => g.versions.some((v) => v.essay_id === desiredEssayId)) ??
    orderedGroups[0];
  const activeVersion =
    activeGroup.versions.find((v) => v.essay_id === desiredEssayId) ?? activeGroup.defaultVersion;
  const showTitleInOption = groups.length > 1;
  const useOptGroups = activeModules.length > 0 && archivedModules.length > 0;

  if (useOptGroups) {
    const currentGroup = document.createElement("optgroup");
    currentGroup.label = t(currentLang, "toolbar.groupCurrent");
    for (const group of activeModules) {
      appendModuleOption(currentGroup, group, showTitleInOption, activeGroup.module);
    }
    projectSelect.appendChild(currentGroup);

    const archivedGroup = document.createElement("optgroup");
    archivedGroup.label = t(currentLang, "toolbar.groupArchived");
    for (const group of archivedModules) {
      appendModuleOption(archivedGroup, group, showTitleInOption, activeGroup.module);
    }
    projectSelect.appendChild(archivedGroup);
  } else {
    for (const group of orderedGroups) {
      appendModuleOption(projectSelect, group, showTitleInOption, activeGroup.module);
    }
  }
  projectSelect.title = activeGroup.displayTitle
    ? `${activeGroup.module} — ${activeGroup.displayTitle}`
    : activeGroup.module;

  if (activeGroup.versions.length <= 1) {
    versionSelectWrap.hidden = true;
    versionSelect.title = "";
  } else {
    versionSelectWrap.hidden = false;
    const hasMixed =
      activeGroup.versions.some((v) => !isArchivedProject(v)) &&
      activeGroup.versions.some(isArchivedProject);
    let activeVersionTooltip = "";
    for (const ver of activeGroup.versions) {
      const opt = document.createElement("option");
      opt.value = ver.essay_id;
      const verNum = parseVersionNumber(ver.essay_id);
      const baseLabel = verNum !== null ? `v${verNum}` : ver.essay_id;
      const archived = isArchivedProject(ver);
      opt.textContent = archived
        ? fmtVersionReadOnly(currentLang, baseLabel)
        : hasMixed
          ? fmtVersionCurrent(currentLang, baseLabel)
          : baseLabel;
      if (ver.essay_id === activeVersion.essay_id) {
        opt.selected = true;
        const verTitle = ver.title.trim();
        const tooltipBase = verTitle ? `${ver.essay_id} — ${verTitle}` : ver.essay_id;
        const verBadge = archived
          ? t(currentLang, "badge.readOnly")
          : hasMixed
            ? t(currentLang, "toolbar.groupCurrent")
            : "";
        activeVersionTooltip = verBadge ? `${tooltipBase} (${verBadge})` : tooltipBase;
      }
      versionSelect.appendChild(opt);
    }
    versionSelect.title = activeVersionTooltip;
  }

  syncRefreshBtnDisabled();
}

function resetTrashState(): void {
  trashConfirmOpenForEssayId = null;
  if (!trashInFlight) {
    trashOpSeq += 1;
  }
}

async function handleTrashConfirm(payload: SourcesViewPayload): Promise<void> {
  const targetEssayId = payload.active_essay_id;
  const expectedSha = payload.trash_state_sha256;
  if (trashInFlight || !targetEssayId || !expectedSha) {
    return;
  }
  const mySeq = ++trashOpSeq;
  trashInFlight = true;
  syncRefreshBtnDisabled();
  setNotice(t(currentLang, "trash.waitingOsPopup"), "warn");
  render();
  try {
    const result = await app.callServerTool({
      name: "essay_ui_delete_archived",
      arguments: {
        essay_id: targetEssayId,
        expected_state_sha256: expectedSha,
      },
    });
    if (mySeq !== trashOpSeq) {
      return;
    }
    const sc = isRecord(result.structuredContent) ? result.structuredContent : null;
    const data = sc && isRecord(sc.data) ? sc.data : null;
    const errorCode = sc ? asString(sc.error_code) : "";
    const serverSummary = sc ? asString(sc.summary).trim() : "";

    if (!result.isError && data && data.trashed === true) {
      trashInFlight = false;
      trashConfirmOpenForEssayId = null;
      selectedEssayId = undefined;
      flowSelection = null;
      selectedEventId = null;
      resetWsForEssaySwitch();
      resetDraftForEssaySwitch();
      const doneText =
        currentLang === "en" && serverSummary ? serverSummary : t(currentLang, "trash.doneBanner");
      setNotice(doneText, "ok");
      await fetchSourcesState(undefined, { keepNotice: true });
      const nextEssay = currentPayload?.active_essay_id ?? undefined;
      if (activeTab === "writing_sheet") {
        void fetchWritingSheetState(nextEssay, { keepNotice: true });
      } else if (activeTab === "draft") {
        void fetchDraftState(nextEssay, { keepNotice: true });
      }
      return;
    }

    if (!result.isError && data && data.canceled === true) {
      trashInFlight = false;
      trashConfirmOpenForEssayId = null;
      pendingFocusKey = "trash-archived-btn";
      const canceledText =
        currentLang === "en" && serverSummary
          ? serverSummary
          : t(currentLang, "trash.canceledBanner");
      setNotice(canceledText, "warn");
      render();
      return;
    }

    trashInFlight = false;
    trashConfirmOpenForEssayId = null;
    const errMsg = serverSummary || t(currentLang, "trash.errorFallback");
    setNotice(errMsg, "error");
    if (errorCode === "stale-trash-state") {
      await fetchSourcesState(targetEssayId, { keepNotice: true });
      return;
    }
    pendingFocusKey = "trash-archived-btn";
    render();
  } catch {
    if (mySeq !== trashOpSeq) {
      return;
    }
    trashInFlight = false;
    trashConfirmOpenForEssayId = null;
    pendingFocusKey = "trash-archived-btn";
    setNotice(t(currentLang, "trash.errorFallback"), "error");
    render();
  } finally {
    syncRefreshBtnDisabled();
  }
}

function buildTrashConfirmStrip(payload: SourcesViewPayload): HTMLElement {
  const strip = el("div", "trash-confirm-strip");
  strip.id = "trash-confirm-strip";
  strip.setAttribute("role", "region");
  strip.setAttribute("aria-label", t(currentLang, "trash.confirmTitle"));

  const head = el("div", "trash-confirm-header");
  head.appendChild(el("strong", "trash-confirm-title", t(currentLang, "trash.confirmTitle")));
  if (payload.active_essay_id) {
    head.appendChild(el("span", "pill pill-mono", payload.active_essay_id));
  }
  strip.appendChild(head);

  strip.appendChild(
    el(
      "p",
      "trash-confirm-body",
      payload.trash_scope === "module"
        ? t(currentLang, "trash.confirmBodyModule")
        : t(currentLang, "trash.confirmBodyVersion"),
    ),
  );
  strip.appendChild(el("p", "trash-confirm-safe", t(currentLang, "trash.confirmDocsSafe")));

  if (trashInFlight) {
    const waiting = el("p", "trash-confirm-waiting", t(currentLang, "trash.waitingOsPopup"));
    waiting.setAttribute("role", "status");
    waiting.setAttribute("aria-live", "polite");
    strip.appendChild(waiting);
  }

  const actions = el("div", "trash-confirm-actions");
  const confirmBtn = el(
    "button",
    "btn btn-compact btn-trash-confirm",
    t(currentLang, "trash.confirmAction"),
  );
  confirmBtn.type = "button";
  confirmBtn.dataset.focusKey = "trash-confirm-btn";
  confirmBtn.disabled = trashInFlight;
  confirmBtn.addEventListener("click", () => {
    void handleTrashConfirm(payload);
  });

  const cancelBtn = el(
    "button",
    "btn btn-compact btn-secondary",
    t(currentLang, "trash.cancelAction"),
  );
  cancelBtn.type = "button";
  cancelBtn.dataset.focusKey = "trash-cancel-btn";
  cancelBtn.disabled = trashInFlight;
  cancelBtn.addEventListener("click", () => {
    if (trashInFlight) {
      return;
    }
    trashConfirmOpenForEssayId = null;
    pendingFocusKey = "trash-archived-btn";
    render();
  });

  actions.appendChild(confirmBtn);
  actions.appendChild(cancelBtn);
  strip.appendChild(actions);
  return strip;
}

function renderEssayHeader(payload: SourcesViewPayload): HTMLElement | null {
  const hidePhaseAndReview = activeTab === "progress" || activeTab === "draft";
  const canShowTrash = Boolean(
    payload.read_only &&
      payload.active_essay_id &&
      payload.can_trash_archived &&
      payload.trash_scope &&
      payload.trash_state_sha256,
  );
  const hasMeta = hidePhaseAndReview
    ? Boolean(payload.referencing_style_label) || payload.read_only
    : Boolean(payload.referencing_style_label) ||
      Boolean(payload.phase) ||
      payload.read_only ||
      payload.review_passed !== null;
  const normalizeHeaderText = (value: string): string => value.trim().replace(/\s+/g, " ");
  const titleText = payload.essay_title.trim();
  const questionText = payload.essay_question.trim();
  if (!titleText && !questionText && !hasMeta) {
    return null;
  }
  const header = el("section", "essay-header");
  if (titleText) {
    header.appendChild(el("h2", "essay-title", titleText));
  }
  if (questionText && normalizeHeaderText(questionText) !== normalizeHeaderText(titleText)) {
    header.appendChild(el("p", "essay-question", questionText));
  }
  if (hasMeta) {
    const meta = el("div", "essay-meta");
    const textItems: string[] = [];
    if (payload.referencing_style_label) {
      textItems.push(
        localizeReferencingStyle(
          currentLang,
          payload.referencing_style,
          payload.referencing_style_label,
        ),
      );
    }
    if (!hidePhaseAndReview && payload.phase) {
      textItems.push(formatPhase(payload.phase));
    }
    textItems.forEach((item, index) => {
      if (index > 0) {
        meta.appendChild(el("span", "essay-meta-sep", "·"));
      }
      meta.appendChild(el("span", undefined, item));
    });
    if (payload.read_only) {
      meta.appendChild(el("span", "pill pill-warning", t(currentLang, "badge.readOnly")));
    }
    if (canShowTrash && payload.active_essay_id) {
      const targetId = payload.active_essay_id;
      const isConfirmOpen = trashConfirmOpenForEssayId === targetId;
      const trashBtn = el(
        "button",
        "btn btn-compact btn-trash-archived",
        t(currentLang, "trash.button"),
      );
      trashBtn.type = "button";
      trashBtn.dataset.focusKey = "trash-archived-btn";
      trashBtn.setAttribute("aria-expanded", String(isConfirmOpen));
      trashBtn.setAttribute("aria-controls", "trash-confirm-strip");
      trashBtn.disabled = trashInFlight;
      trashBtn.addEventListener("click", () => {
        if (trashInFlight) {
          return;
        }
        if (trashConfirmOpenForEssayId === targetId) {
          trashConfirmOpenForEssayId = null;
          pendingFocusKey = "trash-archived-btn";
        } else {
          trashConfirmOpenForEssayId = targetId;
          pendingFocusKey = "trash-cancel-btn";
        }
        render();
      });
      meta.appendChild(trashBtn);
    }
    if (!hidePhaseAndReview && payload.review_passed !== null) {
      if (!payload.review_is_current) {
        meta.appendChild(el("span", "pill pill-warning", t(currentLang, "badge.reviewOutdated")));
      } else if (payload.review_passed) {
        meta.appendChild(el("span", "pill pill-cited", t(currentLang, "badge.reviewPassed")));
      } else {
        meta.appendChild(el("span", "pill pill-danger", t(currentLang, "badge.reviewNotes")));
      }
    }
    header.appendChild(meta);
    if (canShowTrash && payload.active_essay_id && trashConfirmOpenForEssayId === payload.active_essay_id) {
      header.appendChild(buildTrashConfirmStrip(payload));
    }
  }
  return header;
}

function renderFilterRow(payload: SourcesViewPayload | null): void {
  filterRow.textContent = "";
  const counts = payload?.counts ?? {
    total: 0,
    cited: 0,
    planned: 0,
    unused: 0,
    retracted: 0,
    missing_pdf: 0,
  };
  const items: Array<{ key: FilterKey; label: string; ariaLabel?: string; count: number }> = [
    { key: "all", label: t(currentLang, "filter.all"), count: counts.total },
    {
      key: "cited",
      label: t(currentLang, "filter.cited"),
      ariaLabel: t(currentLang, "filter.citedAria"),
      count: counts.cited,
    },
    { key: "planned", label: t(currentLang, "filter.planned"), count: counts.planned },
    { key: "unused", label: t(currentLang, "filter.unused"), count: counts.unused },
  ];
  for (const item of items) {
    const btn = el("button", "filter-pill");
    btn.type = "button";
    btn.dataset.focusKey = `filter-pill:${item.key}`;
    btn.setAttribute("aria-pressed", String(activeFilter === item.key));
    if (item.ariaLabel) {
      btn.setAttribute("aria-label", item.ariaLabel);
    }
    btn.appendChild(document.createTextNode(item.label));
    btn.appendChild(el("span", "filter-count", String(item.count)));
    btn.addEventListener("click", () => {
      activeFilter = item.key;
      pendingFocusKey = `filter-pill:${item.key}`;
      render();
    });
    filterRow.appendChild(btn);
  }
}

function renderSourceCard(card: SourceCardView, payload: SourcesViewPayload): HTMLElement {
  const article = el(
    "article",
    card.retracted ? "source-card source-card-retracted" : "source-card",
  );
  article.dataset.sourceId = card.source_id;

  const badges = el("div", "card-badges");
  badges.appendChild(el("span", "pill pill-mono", `@${card.source_id}`));
  badges.appendChild(el("span", `pill pill-${card.status}`, statusLabel(card.status)));
  if (card.retracted) {
    badges.appendChild(el("span", "pill pill-danger", t(currentLang, "badge.retracted")));
  }
  if (card.missing_pdf) {
    badges.appendChild(el("span", "pill pill-warning", t(currentLang, "badge.pdfMissing")));
  }
  article.appendChild(badges);

  const heading = el("div", "card-heading");
  heading.appendChild(el("div", "card-citation", card.short_citation));
  const showTranslatedTitle =
    currentLang !== "en" && Boolean(card.translated_title && card.translated_title.trim());
  heading.appendChild(
    el(
      "h3",
      "card-title",
      showTranslatedTitle ? card.translated_title : card.title || card.source_id,
    ),
  );
  if (showTranslatedTitle && card.title && card.title !== card.translated_title) {
    heading.appendChild(el("div", "card-title-sub", card.title));
  }
  if (card.journal) {
    heading.appendChild(el("div", "card-meta", card.journal));
  } else if (!card.formatted_reference && card.locator) {
    heading.appendChild(el("div", "card-meta", card.locator));
  }
  article.appendChild(heading);

  const actions = el("div", "card-actions");
  if (card.pdf_file_uri && canOpenPdfPane) {
    const uri = card.pdf_file_uri;
    const openBtn = el("button", "btn btn-compact", t(currentLang, "card.openPdf"));
    openBtn.type = "button";
    openBtn.addEventListener("click", async () => {
      openBtn.disabled = true;
      try {
        const result = await app.request(
          {
            method: "com.google.antigravity/toggle-aux-pane",
            params: { tabType: "fileView", uri },
          },
          ToggleAuxPaneResultSchema,
        );
        if (result.isError) {
          setNotice(t(currentLang, "notice.pdfOpenError"));
        } else {
          setNotice(null);
        }
      } catch (err) {
        const code = isRecord(err) ? err.code : undefined;
        if (code === -32601) {
          canOpenPdfPane = false;
          setNotice(t(currentLang, "notice.pdfOpenUnsupported"));
          render();
        } else {
          setNotice(t(currentLang, "notice.pdfOpenError"));
        }
      } finally {
        openBtn.disabled = false;
      }
    });
    actions.appendChild(openBtn);
  }

  if (canUpdateModelContext) {
    const askBtn = el("button", "btn btn-compact", t(currentLang, "card.askSource"));
    askBtn.type = "button";
    askBtn.addEventListener("click", async () => {
      askBtn.disabled = true;
      try {
        await app.updateModelContext({
          content: [
            {
              type: "text",
              text: buildAskContextText(card),
              _meta: {
                "com.google.antigravity/ui": {
                  label: sanitizeSingleLine(
                    `@${card.source_id} — ${card.short_citation}`,
                    MAX_ASK_LABEL_CHARS,
                  ),
                },
              },
            },
          ],
        });
        askBtn.textContent = t(currentLang, "card.attached");
        window.setTimeout(() => {
          askBtn.textContent = t(currentLang, "card.askSource");
        }, 1500);
      } catch {
        setNotice(t(currentLang, "notice.attachError"), "error");
      } finally {
        askBtn.disabled = false;
      }
    });
    actions.appendChild(askBtn);
  }

  if (actions.childNodes.length > 0) {
    article.appendChild(actions);
  }

  const showLocalizedSummary =
    currentLang !== "en" && Boolean(card.summary_localized && card.summary_localized.trim());
  if (showLocalizedSummary || card.key_findings.length > 0) {
    const findingsBlock = el("div", "section-block");
    findingsBlock.appendChild(el("h4", "section-label", t(currentLang, "card.whatPaperSays")));
    const list = el("ul", "bullet-list");
    if (showLocalizedSummary) {
      list.appendChild(el("li", undefined, card.summary_localized));
    }
    for (const finding of card.key_findings) {
      list.appendChild(el("li", undefined, finding));
    }
    findingsBlock.appendChild(list);
    article.appendChild(findingsBlock);
  }

  const hasUsage =
    card.draft_citations.length > 0 ||
    card.draft_sections.length > 0 ||
    card.planned_claims.length > 0 ||
    card.review_notes.length > 0;
  if (hasUsage) {
    const usageBlock = el("div", "section-block");
    const headerRow = el("div", "section-header-row");
    headerRow.appendChild(el("h4", "section-label", t(currentLang, "card.usedInEssay")));
    const verifyControl = buildVerificationControl(card, payload);
    if (verifyControl) {
      headerRow.appendChild(verifyControl);
    }
    usageBlock.appendChild(headerRow);

    if (card.draft_citations.length > 0) {
      const pairsWrap = el("div", "usage-pairs");
      const visibleCount = 3;
      const visible = card.draft_citations.slice(0, visibleCount);
      const rest = card.draft_citations.slice(visibleCount);
      for (const cit of visible) {
        pairsWrap.appendChild(buildDraftProofPair(cit));
      }
      if (rest.length > 0) {
        const moreDetails = el("details", "disclosure-inline");
        moreDetails.appendChild(
          el("summary", "details-summary", fmtMoreDraftCitations(currentLang, rest.length)),
        );
        const moreWrap = el("div", "usage-pairs disclosure-inline-body");
        for (const cit of rest) {
          moreWrap.appendChild(buildDraftProofPair(cit));
        }
        moreDetails.appendChild(moreWrap);
        pairsWrap.appendChild(moreDetails);
      }
      usageBlock.appendChild(pairsWrap);

      const draftedSectionIds = new Set(card.draft_citations.map((c) => c.section_id));
      const remainingPlanned = card.planned_claims.filter(
        (claim) => !draftedSectionIds.has(claim.section_id),
      );
      if (remainingPlanned.length > 0) {
        usageBlock.appendChild(el("div", "usage-sublabel", t(currentLang, "card.planned")));
        const plannedWrap = el("div", "usage-pairs");
        for (const claim of remainingPlanned) {
          plannedWrap.appendChild(buildPlannedProofPair(claim));
        }
        usageBlock.appendChild(plannedWrap);
      }
    } else if (card.draft_sections.length > 0) {
      const list = el("ul", "bullet-list");
      for (const sec of card.draft_sections) {
        const li = document.createElement("li");
        const label = sec.heading || sec.section_id || t(currentLang, "card.sectionFallback");
        li.appendChild(el("span", "usage-section-name", label));
        li.appendChild(
          document.createTextNode(fmtSectionCitationCount(currentLang, sec.citation_count)),
        );
        if (sec.pages.length > 0) {
          const pageText =
            currentLang === "en"
              ? ` · p. ${sec.pages.join(", ")}`
              : currentLang === "zh-HK"
                ? ` · 第 ${sec.pages.join(", ")} 頁`
                : ` · 第 ${sec.pages.join(", ")} 页`;
          li.appendChild(el("span", "bullet-meta", pageText));
        }
        list.appendChild(li);
      }
      usageBlock.appendChild(list);
      if (card.planned_claims.length > 0) {
        usageBlock.appendChild(el("div", "usage-sublabel", t(currentLang, "card.planned")));
        const plannedWrap = el("div", "usage-pairs");
        for (const claim of card.planned_claims) {
          plannedWrap.appendChild(buildPlannedProofPair(claim));
        }
        usageBlock.appendChild(plannedWrap);
      }
    } else if (card.planned_claims.length > 0) {
      const plannedWrap = el("div", "usage-pairs");
      for (const claim of card.planned_claims) {
        plannedWrap.appendChild(buildPlannedProofPair(claim));
      }
      usageBlock.appendChild(plannedWrap);
    }

    for (const note of card.review_notes) {
      const callout = el(
        "div",
        note.severity === "blocker" ? "review-callout review-callout-blocker" : "review-callout",
      );
      const header = el("div", "review-callout-header");
      header.appendChild(
        el(
          "span",
          note.severity === "blocker" ? "pill pill-danger" : "pill pill-warning",
          note.severity === "blocker"
            ? t(currentLang, "badge.needsFixing")
            : t(currentLang, "badge.suggestion"),
        ),
      );
      if (note.section_id) {
        const sectionLabel = sectionHeadingForNote(card, note.section_id);
        if (sectionLabel) {
          header.appendChild(el("span", "bullet-meta", sectionLabel));
        }
      }
      if (!payload.review_is_current) {
        header.appendChild(el("span", "bullet-meta", t(currentLang, "badge.outdatedReview")));
      }
      callout.appendChild(header);
      const addNoteLine = (label: string, text: string): void => {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", `${label} `));
        p.appendChild(document.createTextNode(text));
        callout.appendChild(p);
      };
      if (note.essay_claim) {
        addNoteLine(t(currentLang, "card.yourDraft"), note.essay_claim);
      }
      if (note.source_says) {
        addNoteLine(t(currentLang, "card.paperSays"), note.source_says);
      }
      if (note.suggested_fix) {
        addNoteLine(t(currentLang, "card.suggestedEdit"), note.suggested_fix);
      }
      usageBlock.appendChild(callout);
    }
    article.appendChild(usageBlock);
  }

  const hasExcerpts = card.quotes.length > 0 || card.printed_pages.length > 0;
  if (card.formatted_reference || hasExcerpts) {
    const disclosures = el("div", "card-disclosures");

    if (card.formatted_reference) {
      const citationDetails = el("details", "disclosure");
      citationDetails.appendChild(el("summary", "details-summary", t(currentLang, "card.fullCitation")));
      const citationBody = el("div", "citation-disclosure-body");
      citationBody.appendChild(el("p", "citation-text", card.formatted_reference));
      const copyBtn = el("button", "btn btn-compact", t(currentLang, "card.copy"));
      copyBtn.type = "button";
      copyBtn.addEventListener("click", async () => {
        const ok = await copyText(sanitizeUiText(card.formatted_reference));
        copyBtn.textContent = ok ? t(currentLang, "card.copied") : t(currentLang, "card.copyFailed");
        window.setTimeout(() => {
          copyBtn.textContent = t(currentLang, "card.copy");
        }, 1500);
      });
      citationBody.appendChild(copyBtn);
      citationDetails.appendChild(citationBody);
      disclosures.appendChild(citationDetails);
    }

    if (hasExcerpts) {
      const details = el("details", "disclosure");
      const baseExcerpts = t(currentLang, "card.excerpts");
      const summaryLabel =
        card.quotes.length > 0 ? `${baseExcerpts} (${card.quotes.length})` : baseExcerpts;
      details.appendChild(el("summary", "details-summary", summaryLabel));
      const body = el("div", "excerpts-body");
      if (card.printed_pages.length > 0) {
        body.appendChild(
          el(
            "div",
            "card-meta",
            `${t(currentLang, "card.verifiedPages")} ${card.printed_pages.join(", ")}`,
          ),
        );
      }
      for (const quote of card.quotes) {
        body.appendChild(el("blockquote", "excerpt-quote", quote));
      }
      details.appendChild(body);
      disclosures.appendChild(details);
    }

    article.appendChild(disclosures);
  }

  return article;
}

function tonePillClass(tone: ActivityTone): string {
  if (tone === "ok") {
    return "pill pill-cited";
  }
  if (tone === "info") {
    return "pill pill-planned";
  }
  if (tone === "warn") {
    return "pill pill-warning";
  }
  if (tone === "danger") {
    return "pill pill-danger";
  }
  return "pill pill-unused";
}

function defaultFlowSelection(activity: ActivityViewPayload): FlowSelection {
  if (activity.events.some((ev) => ev.kind === "review_round")) {
    return { kind: "node", id: "reviewer" };
  }
  if (activity.readiness.is_ready) {
    return { kind: "node", id: "final" };
  }
  if (activity.latest_draft_number !== null) {
    return { kind: "node", id: "writer" };
  }
  return { kind: "node", id: "you" };
}

function ensureFlowSelection(essayId: string | null, activity: ActivityViewPayload): FlowSelection {
  if (selectedForEssayId !== essayId || flowSelection === null) {
    selectedForEssayId = essayId;
    flowSelection = defaultFlowSelection(activity);
    selectedEventId = null;
  }
  return flowSelection;
}

function selectFlow(
  next: FlowSelection,
  eventId: string | null = null,
  focusKey: string | null = null,
): void {
  flowSelection = next;
  selectedEventId = eventId;
  pendingFocusKey = focusKey;
  render();
}

function createFlowSvg(edges: ActivityFlowEdge[], selection: FlowSelection): SVGSVGElement {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("class", "flow-svg");
  svg.setAttribute("viewBox", "0 0 940 216");
  svg.setAttribute("aria-hidden", "true");

  const defs = document.createElementNS(ns, "defs");
  const markerTones: Array<{ id: string; color: string }> = [
    { id: "neutral", color: "var(--ui-border-primary)" },
    { id: "ok", color: "var(--ui-text-success)" },
    { id: "info", color: "var(--ui-text-info)" },
    { id: "warn", color: "var(--ui-text-warning)" },
    { id: "danger", color: "var(--ui-text-danger)" },
  ];
  for (const mt of markerTones) {
    const marker = document.createElementNS(ns, "marker");
    marker.setAttribute("id", `flow-arrow-${mt.id}`);
    marker.setAttribute("viewBox", "0 0 10 10");
    marker.setAttribute("refX", "8");
    marker.setAttribute("refY", "5");
    marker.setAttribute("markerWidth", "6");
    marker.setAttribute("markerHeight", "6");
    marker.setAttribute("orient", "auto-start-reverse");
    const head = document.createElementNS(ns, "path");
    head.setAttribute("d", "M 1 1.5 L 8.5 5 L 1 8.5 z");
    head.setAttribute("fill", mt.color);
    marker.appendChild(head);
    defs.appendChild(marker);
  }
  svg.appendChild(defs);

  const paths: Record<string, string> = {
    you_to_writer: "M 168 94 L 201 94",
    writer_to_fact_check: "M 357 94 L 390 94",
    fact_check_to_reviewer: "M 546 94 L 579 94",
    reviewer_to_final: "M 735 94 L 768 94",
    reviewer_to_writer: "M 659 142 C 659 196, 281 196, 281 145",
  };

  for (const edge of edges) {
    if (!Object.prototype.hasOwnProperty.call(paths, edge.edge_id)) {
      continue;
    }
    const d = paths[edge.edge_id];
    const isSelected = selection.kind === "edge" && selection.id === edge.edge_id;
    const isLoop = edge.edge_id === "reviewer_to_writer";
    const classes = ["flow-edge-path"];
    if (isLoop) {
      classes.push("flow-edge-path-loop");
    }
    if (edge.tone !== "neutral") {
      classes.push(`flow-edge-path-${edge.tone}`);
    }
    if (!edge.active && !isSelected) {
      classes.push("flow-edge-path-inactive");
    }
    if (isSelected) {
      classes.push("flow-edge-path-selected");
    }
    const path = document.createElementNS(ns, "path");
    path.setAttribute("d", d);
    path.setAttribute("class", classes.join(" "));
    path.setAttribute("marker-end", `url(#flow-arrow-${edge.tone})`);
    svg.appendChild(path);
  }
  return svg;
}

interface DecisionAiSummary {
  hasDecisionAi: boolean;
  sourceRankingRan: boolean;
  legacyClaimPills: DecisionCheckPill[];
  usedLocalBackup: boolean;
}

function summarizeDecisionAi(payload: SourcesViewPayload): DecisionAiSummary {
  const lanes = payload.decision_ai_audit?.lanes ?? [];
  const usedLocalBackup = (payload.decision_ai_audit?.fallback_to_local_count ?? 0) > 0;
  const sourceRankingRan = lanes.some((lane) => lane.stage === "discovery_rerank");

  let supported = 0;
  let contradicted = 0;
  let overclaims = 0;
  let notAddressed = 0;
  let uncertain = 0;
  let totalVerdicts = 0;
  for (const src of payload.sources) {
    const v = src.decision_verdicts;
    if (!v || v.total <= 0) {
      continue;
    }
    supported += v.supported;
    contradicted += v.contradicted;
    overclaims += v.overclaims;
    notAddressed += v.not_addressed;
    uncertain += v.uncertain;
    totalVerdicts += v.total;
  }

  const legacyClaimPills: DecisionCheckPill[] = [];
  const pushPill = (label: string, count: number, tone: ActivityTone): void => {
    if (count > 0 && legacyClaimPills.length < MAX_CHECK_PILLS) {
      legacyClaimPills.push({ label, count: Math.min(count, MAX_CHECK_COUNT), tone });
    }
  };
  pushPill("Supported", supported, "ok");
  pushPill("Goes further than paper", overclaims, "warn");
  pushPill("Not covered", notAddressed, "warn");
  pushPill("Contradicts paper", contradicted, "danger");
  pushPill("Needs a closer look", uncertain, "neutral");

  return {
    hasDecisionAi: lanes.length > 0 || totalVerdicts > 0,
    sourceRankingRan,
    legacyClaimPills,
    usedLocalBackup,
  };
}

function buildFlowGraph(
  payload: SourcesViewPayload,
  activity: ActivityViewPayload,
  selection: FlowSelection,
): HTMLElement {
  const decisionAi = summarizeDecisionAi(payload);
  const frame = el("div", "flow-frame");
  const scroll = el("div", "flow-scroll");
  const canvas = el("div", "flow-canvas");
  canvas.setAttribute("role", "group");
  canvas.setAttribute("aria-label", t(currentLang, "flow.ariaLabel"));

  canvas.appendChild(createFlowSvg(activity.flow_edges, selection));

  const edgePositions: Record<string, { left: number; top: number }> = {
    you_to_writer: { left: 186, top: 14 },
    writer_to_fact_check: { left: 375, top: 14 },
    fact_check_to_reviewer: { left: 564, top: 14 },
    reviewer_to_final: { left: 753, top: 14 },
    reviewer_to_writer: { left: 470, top: 178 },
  };
  for (const edge of activity.flow_edges) {
    if (!Object.prototype.hasOwnProperty.call(edgePositions, edge.edge_id)) {
      continue;
    }
    const pos = edgePositions[edge.edge_id];
    const isSelected = selection.kind === "edge" && selection.id === edge.edge_id;
    const classes = ["flow-edge-pill"];
    if (edge.tone !== "neutral") {
      classes.push(`flow-edge-pill-${edge.tone}`);
    }
    if (isSelected) {
      classes.push("flow-edge-pill-selected");
    }
    const focusKey = `edge:${edge.edge_id}`;
    const localEdgeLabel = localizeKnownText(currentLang, edge.label || edge.edge_id);
    const pill = el("button", classes.join(" "), localEdgeLabel);
    pill.type = "button";
    pill.dataset.edgeId = edge.edge_id;
    pill.dataset.focusKey = focusKey;
    pill.style.left = `${pos.left}px`;
    pill.style.top = `${pos.top}px`;
    pill.setAttribute("aria-pressed", String(isSelected));
    pill.setAttribute(
      "aria-label",
      fmtEdgeAriaLabel(
        currentLang,
        t(currentLang, `flow.node.${edge.from_node}`),
        t(currentLang, `flow.node.${edge.to_node}`),
        edge.label,
      ),
    );
    pill.addEventListener("click", () => {
      const defaultEv =
        edge.event_ids.length > 0 ? edge.event_ids[edge.event_ids.length - 1] : null;
      selectFlow({ kind: "edge", id: edge.edge_id }, defaultEv, focusKey);
    });
    canvas.appendChild(pill);
  }

  const roleById = new Map<string, ActivityRoleSummary>();
  for (const role of activity.roles) {
    roleById.set(role.role_id, role);
  }

  const primaryDocx = activity.readiness.deliverables[0]?.filename ?? "";
  const nodes: Array<{
    id: FlowNodeId;
    left: number;
    title: string;
    ariaLabel?: string;
    tooltip?: string;
    subtitle?: string;
    badge: string;
    tone: ActivityTone;
    tag?: string;
    tagTooltip?: string;
  }> = [
    {
      id: "you",
      left: 16,
      title: t(currentLang, "flow.node.you"),
      tooltip: t(currentLang, "flow.desc.you"),
      badge: localizeKnownText(currentLang, roleById.get("you")?.status_label || "Ready to approve"),
      tone: roleById.get("you")?.tone || "neutral",
    },
    {
      id: "writer",
      left: 205,
      title: t(currentLang, "flow.node.writer"),
      tooltip: t(currentLang, "flow.desc.writer"),
      badge: localizeKnownText(
        currentLang,
        roleById.get("writer")?.status_label || "Waiting for plan",
      ),
      tone: roleById.get("writer")?.tone || "neutral",
    },
    {
      id: "fact_check",
      left: 394,
      title: t(currentLang, "flow.node.fact_check"),
      tooltip: decisionAi.hasDecisionAi
        ? t(currentLang, "flow.desc.fact_check_ai")
        : t(currentLang, "flow.desc.fact_check_no_ai"),
      badge: localizeKnownText(
        currentLang,
        roleById.get("fact_check")?.status_label || "Waiting for draft",
      ),
      tone: roleById.get("fact_check")?.tone || "neutral",
      tag: decisionAi.hasDecisionAi
        ? t(currentLang, "badge.secondCheck")
        : t(currentLang, "badge.noAi"),
      tagTooltip: decisionAi.hasDecisionAi
        ? t(currentLang, "flow.desc.fact_check_ai")
        : t(currentLang, "flow.desc.fact_check_no_ai"),
    },
    {
      id: "reviewer",
      left: 583,
      title: t(currentLang, "flow.node.reviewer"),
      ariaLabel: t(currentLang, "flow.node.reviewerFull"),
      tooltip: t(currentLang, "flow.desc.reviewer"),
      badge: localizeKnownText(
        currentLang,
        roleById.get("reviewer")?.status_label || "Waiting for checks",
      ),
      tone: roleById.get("reviewer")?.tone || "neutral",
      tag: t(currentLang, "badge.separateReadOnly"),
      tagTooltip: t(currentLang, "flow.desc.reviewer"),
    },
    {
      id: "final",
      left: 772,
      title: t(currentLang, "flow.node.final"),
      subtitle: primaryDocx || undefined,
      tooltip: localizeKnownText(currentLang, activity.readiness.headline),
      badge: localizeKnownText(currentLang, activity.readiness.status_label),
      tone: activity.readiness.tone,
    },
  ];

  for (const node of nodes) {
    const isSelected = selection.kind === "node" && selection.id === node.id;
    const classes = ["flow-node"];
    if (node.id === "reviewer") {
      classes.push("flow-node-reviewer");
    }
    if (isSelected) {
      classes.push("flow-node-selected");
    }
    const focusKey = `node:${node.id}`;
    const card = el("button", classes.join(" "));
    card.type = "button";
    card.dataset.nodeId = node.id;
    card.dataset.focusKey = focusKey;
    card.style.left = `${node.left}px`;
    card.setAttribute("aria-pressed", String(isSelected));
    if (node.ariaLabel) {
      card.setAttribute("aria-label", `${node.ariaLabel}: ${node.badge}`);
    }
    if (node.tooltip) {
      card.title = node.tooltip;
    }

    const head = el("div", "flow-node-head");
    if (node.tag) {
      const tagEl = el("span", "flow-node-tag", node.tag);
      if (node.tagTooltip) {
        tagEl.title = node.tagTooltip;
      }
      head.appendChild(tagEl);
    }
    head.appendChild(el("span", "flow-node-title", node.title));
    if (node.subtitle) {
      const subEl = el("p", "flow-node-sub", node.subtitle);
      subEl.title = node.subtitle;
      head.appendChild(subEl);
    }
    card.appendChild(head);

    const badgeClasses = ["flow-node-badge"];
    if (node.tone !== "neutral") {
      badgeClasses.push(`flow-node-badge-${node.tone}`);
    }
    card.appendChild(el("span", badgeClasses.join(" "), node.badge));

    card.addEventListener("click", () => {
      selectFlow({ kind: "node", id: node.id }, null, focusKey);
    });
    canvas.appendChild(card);
  }

  scroll.appendChild(canvas);
  frame.appendChild(scroll);
  return frame;
}

function buildDeliverablesList(deliverables: ActivityDeliverable[]): HTMLElement {
  const list = el("div", "deliverable-list");
  for (const item of deliverables) {
    const row = el("div", "deliverable-row");
    const info = el("div", "deliverable-info");
    info.appendChild(el("span", "deliverable-name", item.filename));
    info.appendChild(
      el("span", "deliverable-label", localizeDeliverableLabel(currentLang, item.key, item.label)),
    );
    row.appendChild(info);

    if (item.file_uri && canOpenPdfPane) {
      const uri = item.file_uri;
      const btn = el("button", "btn btn-compact", t(currentLang, "detail.openWordFile"));
      btn.type = "button";
      btn.setAttribute("aria-label", fmtOpenWordAria(currentLang, item.filename));
      btn.addEventListener("click", async () => {
        btn.disabled = true;
        try {
          const result = await app.request(
            {
              method: "com.google.antigravity/toggle-aux-pane",
              params: { tabType: "fileView", uri },
            },
            ToggleAuxPaneResultSchema,
          );
          if (result.isError) {
            setNotice(t(currentLang, "notice.wordOpenError"));
          } else {
            setNotice(null);
          }
        } catch (err) {
          const code = isRecord(err) ? err.code : undefined;
          if (code === -32601) {
            canOpenPdfPane = false;
            setNotice(t(currentLang, "notice.wordOpenUnsupported"));
            render();
          } else {
            setNotice(t(currentLang, "notice.wordOpenError"));
          }
        } finally {
          btn.disabled = false;
        }
      });
      row.appendChild(btn);
    }
    list.appendChild(row);
  }
  return list;
}

function buildReviewRoundDetail(ev: ActivityTimelineEvent): HTMLElement {
  const wrap = el("div", "detail-section");
  const statusRow = el("div", "detail-badges");
  if (ev.draft_match_label) {
    statusRow.appendChild(
      el(
        "span",
        ev.draft_is_current ? "pill pill-cited" : "pill pill-warning",
        localizeKnownText(currentLang, ev.draft_match_label),
      ),
    );
  }
  if (ev.status_label) {
    statusRow.appendChild(
      el("span", tonePillClass(ev.tone), localizeKnownText(currentLang, ev.status_label)),
    );
  }
  const sepPill = el("span", "pill pill-planned", t(currentLang, "badge.separateReadOnly"));
  sepPill.title = t(currentLang, "flow.desc.reviewer");
  statusRow.appendChild(sepPill);
  wrap.appendChild(statusRow);

  if (ev.examiner_summary) {
    wrap.appendChild(el("p", "detail-summary", localizeKnownText(currentLang, ev.examiner_summary)));
  }

  if (ev.requested_changes.length > 0) {
    const changesBlock = el("div", "detail-section");
    changesBlock.appendChild(el("h4", "section-label", t(currentLang, "detail.changesHeading")));
    for (const ch of ev.requested_changes) {
      const card = el(
        "div",
        ch.severity === "blocker" ? "change-card change-card-blocker" : "change-card",
      );
      const head = el("div", "detail-badges");
      head.appendChild(
        el(
          "span",
          ch.severity === "blocker" ? "pill pill-danger" : "pill pill-warning",
          ch.severity === "blocker"
            ? t(currentLang, "badge.needsUpdating")
            : t(currentLang, "badge.suggestion"),
        ),
      );
      if (ch.section_label) {
        head.appendChild(el("span", "bullet-meta", ch.section_label));
      }
      card.appendChild(head);
      if (ch.reason) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", t(currentLang, "detail.why")));
        p.appendChild(document.createTextNode(localizeKnownText(currentLang, ch.reason)));
        card.appendChild(p);
      }
      if (ch.excerpt) {
        card.appendChild(el("blockquote", "excerpt-quote", ch.excerpt));
      }
      if (ch.suggested_action) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", t(currentLang, "detail.suggestedUpdate")));
        p.appendChild(document.createTextNode(ch.suggested_action));
        card.appendChild(p);
      }
      changesBlock.appendChild(card);
    }
    wrap.appendChild(changesBlock);
  }

  if (ev.claim_checks.length > 0) {
    const claimsBlock = el("div", "detail-section");
    claimsBlock.appendChild(el("h4", "section-label", t(currentLang, "detail.claimByClaim")));
    for (const cc of ev.claim_checks) {
      const card = el("div", "claim-card");
      const head = el("div", "detail-badges");
      const statusPillClass =
        cc.status_label === "Supported"
          ? "pill pill-cited"
          : cc.status_label === "Advisory"
            ? "pill pill-planned"
            : "pill pill-warning";
      const statusPillText =
        cc.status_label === "Supported"
          ? t(currentLang, "badge.supported")
          : cc.status_label === "Advisory"
            ? t(currentLang, "badge.advisory")
            : t(currentLang, "badge.needsRevision");
      head.appendChild(el("span", statusPillClass, statusPillText));
      if (cc.source_id) {
        head.appendChild(el("span", "pill pill-mono", `@${cc.source_id}`));
      }
      if (cc.section_label) {
        head.appendChild(el("span", "bullet-meta", cc.section_label));
      }
      card.appendChild(head);
      if (cc.essay_claim) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", `${t(currentLang, "card.inYourDraft")} `));
        p.appendChild(document.createTextNode(cc.essay_claim));
        card.appendChild(p);
      }
      if (cc.source_says) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", `${t(currentLang, "card.paperSays")} `));
        p.appendChild(document.createTextNode(cc.source_says));
        card.appendChild(p);
      }
      if (cc.suggested_fix) {
        const p = document.createElement("p");
        p.appendChild(el("strong", "review-label", t(currentLang, "detail.suggestedUpdate")));
        p.appendChild(document.createTextNode(cc.suggested_fix));
        card.appendChild(p);
      }
      claimsBlock.appendChild(card);
    }
    wrap.appendChild(claimsBlock);
  }
  return wrap;
}

function buildGenericEventCard(ev: ActivityTimelineEvent): HTMLElement {
  const toneClass =
    ev.tone === "warn" || ev.tone === "danger"
      ? "activity-item activity-item-warn"
      : ev.tone === "ok"
        ? "activity-item activity-item-ok"
        : "activity-item";
  const card = el("div", toneClass);
  const head = el("div", "activity-item-head");
  head.appendChild(el("span", "activity-item-title", localizeKnownText(currentLang, ev.title)));
  if (ev.status_label) {
    head.appendChild(
      el("span", tonePillClass(ev.tone), localizeKnownText(currentLang, ev.status_label)),
    );
  }
  card.appendChild(head);
  if (ev.summary) {
    card.appendChild(el("p", "activity-item-body", localizeKnownText(currentLang, ev.summary)));
  }
  if (ev.updated_sections.length > 0) {
    card.appendChild(
      el(
        "div",
        "activity-item-meta",
        `${t(currentLang, "detail.updatedSections")} ${ev.updated_sections.join(", ")}`,
      ),
    );
  }
  if (ev.fact_check_items.length > 0) {
    const ul = el("ul", "bullet-list");
    for (const item of ev.fact_check_items) {
      ul.appendChild(el("li", undefined, localizeKnownText(currentLang, item)));
    }
    card.appendChild(ul);
  }
  if (ev.deliverables.length > 0) {
    card.appendChild(buildDeliverablesList(ev.deliverables));
  }
  if (ev.timestamp) {
    card.appendChild(el("div", "activity-item-meta", ev.timestamp));
  }
  return card;
}

function buildSelectedDetailPanel(
  payload: SourcesViewPayload,
  activity: ActivityViewPayload,
  selection: FlowSelection,
): HTMLElement {
  const panel = el("section", "detail-panel");
  panel.setAttribute("aria-live", "polite");
  const isFactCheckView =
    (selection.kind === "node" && selection.id === "fact_check") ||
    (selection.kind === "edge" && selection.id === "fact_check_to_reviewer");

  const roleById = new Map<string, ActivityRoleSummary>();
  for (const r of activity.roles) {
    roleById.set(r.role_id, r);
  }
  const edgeById = new Map<string, ActivityFlowEdge>();
  for (const e of activity.flow_edges) {
    edgeById.set(e.edge_id, e);
  }

  let heading = t(currentLang, "toolbar.tabProgress");
  let badgeText = "";
  let badgeTone: ActivityTone = "neutral";
  let matchingEvents: ActivityTimelineEvent[] = [];
  let isFinalNode = false;
  let isReviewView = false;

  if (selection.kind === "edge") {
    const edge = edgeById.get(selection.id);
    if (edge) {
      const fromLabel = t(currentLang, `flow.node.${edge.from_node}`);
      const toLabel = t(currentLang, `flow.node.${edge.to_node}`);
      heading = `${fromLabel} → ${toLabel}`;
      badgeText = localizeKnownText(currentLang, edge.label);
      badgeTone = edge.tone;
      const idSet = new Set(edge.event_ids);
      matchingEvents = activity.events.filter((ev) => idSet.has(ev.event_id));
      isReviewView =
        edge.edge_id === "reviewer_to_writer" || edge.edge_id === "reviewer_to_final";
      isFinalNode = edge.edge_id === "reviewer_to_final" && activity.readiness.is_ready;
    }
  } else if (selection.id === "final") {
    isFinalNode = true;
    heading = t(currentLang, "flow.node.final");
    badgeText = localizeKnownText(currentLang, activity.readiness.status_label);
    badgeTone = activity.readiness.tone;
    matchingEvents = activity.events.filter((ev) => ev.kind === "final_ready");
  } else {
    const role = roleById.get(selection.id);
    if (role) {
      heading = t(currentLang, `flow.node.${role.role_id}`);
      badgeText = localizeKnownText(currentLang, role.status_label);
      badgeTone = role.tone;
      matchingEvents = activity.events.filter((ev) => ev.sender_role === role.role_id);
      isReviewView = role.role_id === "reviewer";
    }
  }

  const header = el("div", "detail-header");
  const titleGroup = el("div", "detail-title-group");
  titleGroup.appendChild(el("h3", "detail-title", heading));
  header.appendChild(titleGroup);
  if (badgeText && !isReviewView) {
    const badges = el("div", "detail-badges");
    badges.appendChild(el("span", tonePillClass(badgeTone), badgeText));
    header.appendChild(badges);
  }
  panel.appendChild(header);

  if (isFactCheckView) {
    const decisionAi = summarizeDecisionAi(payload);
    panel.appendChild(buildFactCheckScorecard(payload, activity.decision_checks, decisionAi));
  }

  if (isFinalNode) {
    const readyWrap = el("div", "detail-section");
    readyWrap.appendChild(
      el("p", "detail-summary", localizeKnownText(currentLang, activity.readiness.headline)),
    );
    if (activity.readiness.deliverables.length > 0) {
      readyWrap.appendChild(buildDeliverablesList(activity.readiness.deliverables));
    } else if (!activity.readiness.is_ready) {
      readyWrap.appendChild(el("div", "empty-state", t(currentLang, "empty.noWordYet")));
    }
    panel.appendChild(readyWrap);
    return panel;
  }

  if (isReviewView) {
    const rounds = matchingEvents.filter((ev) => ev.kind === "review_round");
    if (rounds.length === 0) {
      panel.appendChild(
        el(
          "div",
          "empty-state",
          selection.kind === "edge" && selection.id === "reviewer_to_writer"
            ? t(currentLang, "empty.noRevisionRounds")
            : t(currentLang, "empty.noReviewerCheckYet"),
        ),
      );
      return panel;
    }
    const activeEvent =
      rounds.find((ev) => ev.event_id === selectedEventId) ?? rounds[rounds.length - 1];
    if (rounds.length > 1) {
      const selector = el("div", "round-selector");
      selector.setAttribute("role", "group");
      selector.setAttribute("aria-label", t(currentLang, "detail.reviewRounds"));
      for (const r of rounds) {
        const focusKey = `round:${r.event_id}`;
        const shortLabel = fmtRoundPillLabel(
          currentLang,
          r.round_label,
          r.status_label,
          r.tone,
          r.requested_changes.length,
        );
        const btn = el("button", "round-pill", shortLabel);
        btn.type = "button";
        btn.dataset.focusKey = focusKey;
        btn.setAttribute("aria-pressed", String(r.event_id === activeEvent.event_id));
        btn.addEventListener("click", () => {
          selectedEventId = r.event_id;
          pendingFocusKey = focusKey;
          render();
        });
        selector.appendChild(btn);
      }
      panel.appendChild(selector);
    }
    panel.appendChild(buildReviewRoundDetail(activeEvent));
    return panel;
  }

  if (matchingEvents.length === 0) {
    panel.appendChild(
      el(
        "div",
        "empty-state",
        activity.empty_reason
          ? localizeKnownText(currentLang, activity.empty_reason)
          : t(currentLang, "empty.noStepUpdates"),
      ),
    );
    return panel;
  }

  const list = el("div", "detail-section");
  const ordered = [...matchingEvents].reverse();
  if (ordered.length > 3) {
    const stepBar = el("div", "round-selector");
    stepBar.setAttribute("role", "group");
    stepBar.setAttribute("aria-label", t(currentLang, "detail.steps"));
    const active = ordered.find((ev) => ev.event_id === selectedEventId) ?? ordered[0];
    for (const ev of ordered) {
      const focusKey = `step:${ev.event_id}`;
      const label = localizeKnownText(currentLang, ev.status_label || ev.title);
      const btn = el("button", "round-pill", label);
      btn.type = "button";
      btn.dataset.focusKey = focusKey;
      btn.setAttribute("aria-pressed", String(ev.event_id === active.event_id));
      btn.addEventListener("click", () => {
        selectedEventId = ev.event_id;
        pendingFocusKey = focusKey;
        render();
      });
      stepBar.appendChild(btn);
    }
    panel.appendChild(stepBar);
    list.appendChild(buildGenericEventCard(active));
  } else {
    for (const ev of ordered) {
      list.appendChild(buildGenericEventCard(ev));
    }
  }
  panel.appendChild(list);
  return panel;
}

function renderProgressTab(payload: SourcesViewPayload): HTMLElement {
  const wrap = el("div", "progress-shell");
  const activity = payload.activity;
  if (!activity) {
    wrap.appendChild(el("div", "empty-state", t(currentLang, "empty.noProgress")));
    return wrap;
  }
  const selection = ensureFlowSelection(payload.active_essay_id, activity);
  wrap.appendChild(buildFlowGraph(payload, activity, selection));
  wrap.appendChild(buildSelectedDetailPanel(payload, activity, selection));
  return wrap;
}

function announceStatus(text: string): void {
  if (!srLiveEl || text === lastSrAnnouncement) {
    return;
  }
  lastSrAnnouncement = text;
  srLiveEl.textContent = text;
}

function centerSelectedFlowItem(): void {
  const scroll = contentEl.querySelector<HTMLElement>(".flow-scroll");
  if (!scroll || scroll.scrollWidth <= scroll.clientWidth) {
    return;
  }
  const selected = scroll.querySelector<HTMLElement>(
    ".flow-node-selected, .flow-edge-pill-selected",
  );
  if (!selected) {
    return;
  }
  const itemCenter = selected.classList.contains("flow-edge-pill")
    ? selected.offsetLeft
    : selected.offsetLeft + selected.offsetWidth / 2;
  const maxScroll = Math.max(0, scroll.scrollWidth - scroll.clientWidth);
  scroll.scrollLeft = Math.max(0, Math.min(maxScroll, Math.round(itemCenter - scroll.clientWidth / 2)));
}

function ensureSelectedDraftSentenceVisible(): void {
  if (!draftSelectedKey) {
    return;
  }
  const focusKey = `draft-sent:${draftSelectedKey.sectionId}:${draftSelectedKey.sentenceId}`;
  let sentEl: HTMLElement | null = null;
  for (const node of contentEl.querySelectorAll<HTMLElement>("[data-focus-key]")) {
    if (node.dataset.focusKey === focusKey) {
      sentEl = node;
      break;
    }
  }
  if (!sentEl) {
    return;
  }
  const sr = sentEl.getBoundingClientRect();
  const toolbarEl = document.querySelector<HTMLElement>(".toolbar");
  const drawerEl = contentEl.querySelector<HTMLElement>(".draft-drawer");
  const topBound = (toolbarEl ? toolbarEl.getBoundingClientRect().bottom : 0) + 8;
  const bottomBound = (drawerEl ? drawerEl.getBoundingClientRect().top : window.innerHeight) - 8;
  if (sr.top < topBound) {
    window.scrollBy({ top: sr.top - topBound, behavior: "auto" });
  } else if (sr.bottom > bottomBound) {
    const delta = sr.bottom - bottomBound;
    const maxUp = Math.max(0, sr.top - topBound);
    window.scrollBy({ top: Math.min(delta, maxUp), behavior: "auto" });
  }
}

function isActivelyTypingInContent(): boolean {
  if (isImeComposing) {
    return true;
  }
  const active = document.activeElement;
  if (!(active instanceof HTMLElement) || !contentEl.contains(active)) {
    return false;
  }
  return (
    active.classList.contains("ws-textarea") ||
    active.classList.contains("draft-edit-textarea") ||
    active.classList.contains("draft-ask-input")
  );
}

interface SavedTextFocus {
  kind: "ws-textarea" | "draft-edit" | "draft-ask" | "draft-search";
  sectionId?: string;
  selStart: number | null;
  selEnd: number | null;
}

function captureActiveTextFocus(): SavedTextFocus | null {
  const active = document.activeElement;
  if (!(active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement)) {
    return null;
  }
  if (!contentEl.contains(active)) {
    return null;
  }
  if (active.classList.contains("ws-textarea") && active.dataset.sectionId) {
    return {
      kind: "ws-textarea",
      sectionId: active.dataset.sectionId,
      selStart: active.selectionStart,
      selEnd: active.selectionEnd,
    };
  }
  if (active.classList.contains("draft-edit-textarea")) {
    return { kind: "draft-edit", selStart: active.selectionStart, selEnd: active.selectionEnd };
  }
  if (active.classList.contains("draft-ask-input")) {
    return { kind: "draft-ask", selStart: active.selectionStart, selEnd: active.selectionEnd };
  }
  if (active.id === "draft-search-input") {
    return { kind: "draft-search", selStart: active.selectionStart, selEnd: active.selectionEnd };
  }
  return null;
}

function restoreActiveTextFocus(saved: SavedTextFocus | null): boolean {
  if (!saved) {
    return false;
  }
  let target: HTMLInputElement | HTMLTextAreaElement | null = null;
  if (saved.kind === "ws-textarea" && saved.sectionId) {
    for (const node of contentEl.querySelectorAll<HTMLTextAreaElement>(".ws-textarea")) {
      if (node.dataset.sectionId === saved.sectionId) {
        target = node;
        break;
      }
    }
  } else if (saved.kind === "draft-edit") {
    target = contentEl.querySelector<HTMLTextAreaElement>(".draft-edit-textarea");
  } else if (saved.kind === "draft-ask") {
    target = contentEl.querySelector<HTMLInputElement>(".draft-ask-input");
  } else if (saved.kind === "draft-search") {
    target = contentEl.querySelector<HTMLInputElement>("#draft-search-input");
  }
  if (!target || target.disabled) {
    return false;
  }
  target.focus();
  if (saved.selStart !== null && saved.selEnd !== null) {
    const maxLen = target.value.length;
    try {
      target.setSelectionRange(Math.min(saved.selStart, maxLen), Math.min(saved.selEnd, maxLen));
    } catch {
      // Some browsers restrict setSelectionRange on search inputs.
    }
  }
  return true;
}

function findFocusableByKey(key: string): HTMLElement | null {
  for (const node of document.querySelectorAll<HTMLElement>("[data-focus-key]")) {
    if (node.dataset.focusKey === key) {
      return node;
    }
  }
  return null;
}

function isDisabledControl(node: HTMLElement): boolean {
  return (
    (node instanceof HTMLButtonElement ||
      node instanceof HTMLInputElement ||
      node instanceof HTMLSelectElement ||
      node instanceof HTMLTextAreaElement) &&
    node.disabled
  );
}

function restorePendingFocus(): boolean {
  if (!pendingFocusKey) {
    return false;
  }
  const key = pendingFocusKey;
  pendingFocusKey = null;
  let target = findFocusableByKey(key);
  if ((!target || isDisabledControl(target)) && (key === "draft-nav-prev" || key === "draft-nav-next")) {
    target = findFocusableByKey("draft-section-select");
  }
  if (target && !isDisabledControl(target)) {
    target.focus();
    return true;
  }
  return false;
}

function renderTabBar(): void {
  const isProgress = activeTab === "progress";
  const isSources = activeTab === "sources";
  const isWritingSheet = activeTab === "writing_sheet";
  const isDraft = activeTab === "draft";
  tabProgressBtn.setAttribute("aria-selected", String(isProgress));
  tabSourcesBtn.setAttribute("aria-selected", String(isSources));
  tabWritingSheetBtn.setAttribute("aria-selected", String(isWritingSheet));
  tabDraftBtn.setAttribute("aria-selected", String(isDraft));
  tabProgressBtn.tabIndex = isProgress ? 0 : -1;
  tabSourcesBtn.tabIndex = isSources ? 0 : -1;
  tabWritingSheetBtn.tabIndex = isWritingSheet ? 0 : -1;
  tabDraftBtn.tabIndex = isDraft ? 0 : -1;
  contentEl.setAttribute(
    "aria-labelledby",
    isProgress
      ? "tab-progress"
      : isSources
        ? "tab-sources"
        : isWritingSheet
          ? "tab-writing-sheet"
          : "tab-draft",
  );
  filterRow.hidden = !isSources;
}

function renderChromeOnly(): void {
  applyChromeI18n();
  renderProjectSelect(currentPayload);
  renderTabBar();
  renderFilterRow(currentPayload);
  syncRefreshBtnDisabled();
}

function applyChromeI18n(): void {
  document.documentElement.lang = currentLang;
  document.title = t(currentLang, "app.title");
  if (projectSelectLabel) {
    projectSelectLabel.textContent = t(currentLang, "toolbar.moduleLabel");
  }
  projectSelect.setAttribute("aria-label", t(currentLang, "toolbar.moduleLabel"));
  if (versionSelectLabel) {
    versionSelectLabel.textContent = t(currentLang, "toolbar.versionLabel");
  }
  versionSelect.setAttribute("aria-label", t(currentLang, "toolbar.versionLabel"));
  refreshBtn.textContent = t(currentLang, "toolbar.refresh");
  if (tabRowEl) {
    tabRowEl.setAttribute("aria-label", t(currentLang, "toolbar.tabsLabel"));
  }
  tabProgressBtn.textContent = t(currentLang, "toolbar.tabProgress");
  tabSourcesBtn.textContent = t(currentLang, "toolbar.tabSources");
  tabWritingSheetBtn.textContent = t(currentLang, "toolbar.tabWritingSheet");
  tabDraftBtn.textContent = t(currentLang, "toolbar.tabDraft");
  filterRow.setAttribute("aria-label", t(currentLang, "toolbar.filterLabel"));
}

function cancelWsAutoSave(): void {
  if (wsAutoSaveTimer !== null) {
    window.clearTimeout(wsAutoSaveTimer);
    wsAutoSaveTimer = null;
  }
}

function resetWsForEssaySwitch(): void {
  cancelWsAutoSave();
  wsLoadSeq += 1;
  wsSaveSeq += 1;
  wsLoading = false;
  wsStale = false;
  wsSkipConfirmOpen = false;
  pendingDeferredRender = false;
  wsPayload = null;
  wsEssayId = null;
  wsSaveState = "idle";
  wsBusy = false;
  wsStatusChipEl = null;
  wsDraftNotes.clear();
  wsOpenExcerptByPoint.clear();
  syncRefreshBtnDisabled();
}

function collectWsNotesPayload(): Array<{ section_id: string; text: string }> {
  if (!wsPayload) {
    return [];
  }
  return wsPayload.points.map((pt) => ({
    section_id: pt.section_id,
    text: wsDraftNotes.has(pt.section_id) ? (wsDraftNotes.get(pt.section_id) ?? "") : pt.note_text,
  }));
}

function updateWsChip(state: SaveChipState): void {
  wsSaveState = state;
  applyStatusChip(wsStatusChipEl, currentLang, wsSaveState, wsPayload);
}

function scheduleWsAutoSave(): void {
  if (!wsPayload || !wsPayload.active_essay_id || wsPayload.read_only || !wsPayload.can_edit) {
    return;
  }
  cancelWsAutoSave();
  wsSaveSeq += 1;
  updateWsChip("unsaved");
  const targetEssayId = wsPayload.active_essay_id;
  wsAutoSaveTimer = window.setTimeout(() => {
    wsAutoSaveTimer = null;
    void runWsAutoSave(targetEssayId);
  }, WS_AUTOSAVE_DEBOUNCE_MS);
}

async function runWsAutoSave(targetEssayId: string): Promise<void> {
  if (!wsPayload || wsPayload.active_essay_id !== targetEssayId || wsBusy) {
    return;
  }
  const mySaveSeq = ++wsSaveSeq;
  const notes = collectWsNotesPayload();
  updateWsChip("saving");
  try {
    const result = await app.callServerTool({
      name: "essay_ui_writing_sheet",
      arguments: { action: "autosave", essay_id: targetEssayId, notes },
    });
    if (mySaveSeq !== wsSaveSeq || wsEssayId !== targetEssayId) {
      return;
    }
    if (result.isError) {
      updateWsChip("failed");
      setNotice(t(currentLang, "ws.saveError"), "error");
      return;
    }
    const parsed = parseWritingSheetPayload(result.structuredContent);
    if (!parsed) {
      updateWsChip("failed");
      setNotice(t(currentLang, "ws.saveError"), "error");
      return;
    }
    wsPayload = parsed;
    setNotice(null);
    updateWsChip(parsed.writing_sheet_status === "imported" ? "autosaved" : "idle");
  } catch {
    if (mySaveSeq !== wsSaveSeq || wsEssayId !== targetEssayId) {
      return;
    }
    updateWsChip("failed");
    setNotice(t(currentLang, "ws.saveError"), "error");
  }
}

function syncRefreshBtnDisabled(): void {
  const busy = isLoading || wsLoading || draftLoading || draftSaving || trashInFlight;
  const hasProjects = (currentPayload?.projects.length ?? 0) > 0;
  refreshBtn.disabled = busy;
  projectSelect.disabled = busy || !hasProjects;
  versionSelect.disabled = busy || !hasProjects || versionSelectWrap.hidden;
}

async function fetchWritingSheetState(
  essayId?: string,
  options: { keepNotice?: boolean } = {},
): Promise<void> {
  const myLoadSeq = ++wsLoadSeq;
  const saveSeqAtStart = wsSaveSeq;
  const prevEssayId = wsEssayId;
  const hadPayload = wsPayload !== null;
  wsLoading = true;
  syncRefreshBtnDisabled();
  if (activeTab === "writing_sheet" && (!wsPayload || (essayId && wsEssayId !== essayId))) {
    render();
  }
  try {
    const args: Record<string, unknown> = { action: "load" };
    if (essayId) {
      args.essay_id = essayId;
    }
    const result = await app.callServerTool({
      name: "essay_ui_writing_sheet",
      arguments: args,
    });
    if (myLoadSeq !== wsLoadSeq || saveSeqAtStart !== wsSaveSeq) {
      return;
    }
    if (result.isError) {
      setNotice(t(currentLang, "ws.loadError"), "error");
      return;
    }
    const parsed = parseWritingSheetPayload(result.structuredContent);
    if (!parsed) {
      setNotice(t(currentLang, "ws.loadError"), "error");
      return;
    }
    const essayChanged = wsEssayId !== parsed.active_essay_id;
    const preserveLocalEdits =
      !essayChanged &&
      !parsed.read_only &&
      (wsSaveState === "unsaved" || wsSaveState === "failed");
    wsPayload = parsed;
    wsEssayId = parsed.active_essay_id;
    wsStale = false;
    if (essayChanged) {
      wsDraftNotes.clear();
      wsOpenExcerptByPoint.clear();
      for (const pt of parsed.points) {
        wsDraftNotes.set(pt.section_id, pt.note_text);
      }
    } else if (!preserveLocalEdits) {
      for (const pt of parsed.points) {
        wsDraftNotes.set(pt.section_id, pt.note_text);
      }
    }
    if (!preserveLocalEdits) {
      wsSaveState = parsed.read_only
        ? "readonly"
        : parsed.writing_sheet_status === "imported"
          ? "saved"
          : parsed.writing_sheet_status === "skipped"
            ? "skipped"
            : "idle";
    }
    if (!options.keepNotice) {
      setNotice(null);
    }
  } catch {
    if (myLoadSeq !== wsLoadSeq || saveSeqAtStart !== wsSaveSeq) {
      return;
    }
    setNotice(t(currentLang, "ws.loadError"), "error");
  } finally {
    if (myLoadSeq === wsLoadSeq) {
      wsLoading = false;
      syncRefreshBtnDisabled();
      if (activeTab === "writing_sheet") {
        const sameEssayDisplayed = hadPayload && prevEssayId === wsEssayId;
        if (isImeComposing || (sameEssayDisplayed && isActivelyTypingInContent())) {
          pendingDeferredRender = true;
          renderChromeOnly();
        } else {
          render();
        }
      }
    }
  }
}

interface WsSubmissionOptions {
  action: "skip" | "save";
  collectNotes?: () => Array<{ section_id: string; text: string }> | null;
  savingChip?: SaveChipState;
  stagedChip?: SaveChipState;
  errorKey: string;
  noticeKey: string;
  handoffKind: "saved" | "skipped";
  applyParsed: (parsed: WritingSheetViewPayload | null, essayId: string) => boolean;
}

async function runWsSubmission(opts: WsSubmissionOptions): Promise<void> {
  if (!wsPayload || !wsPayload.active_essay_id || wsBusy || wsPayload.read_only) {
    return;
  }
  cancelWsAutoSave();
  const notes = opts.collectNotes ? opts.collectNotes() : undefined;
  if (notes === null) {
    return;
  }
  const targetEssayId = wsPayload.active_essay_id;
  const mySaveSeq = ++wsSaveSeq;
  wsBusy = true;
  if (opts.savingChip) {
    updateWsChip(opts.savingChip);
  }
  render();
  try {
    const args: Record<string, unknown> = { action: opts.action, essay_id: targetEssayId };
    if (notes !== undefined) {
      args.notes = notes;
    }
    const result = await app.callServerTool({
      name: "essay_ui_writing_sheet",
      arguments: args,
    });
    if (mySaveSeq !== wsSaveSeq || wsEssayId !== targetEssayId) {
      return;
    }
    if (result.isError) {
      updateWsChip("failed");
      setNotice(t(currentLang, opts.errorKey), "error");
      return;
    }
    const rawStructured = isRecord(result.structuredContent) ? result.structuredContent : null;
    const rawData =
      rawStructured && isRecord(rawStructured.data) ? rawStructured.data : rawStructured;
    if (rawData && rawData.staged === true) {
      if (opts.stagedChip) {
        updateWsChip(opts.stagedChip);
      }
      setNotice(t(currentLang, "ws.stagedConfirmNotice"), "warn");
      void fetchWritingSheetState(targetEssayId, { keepNotice: true });
      return;
    }
    const parsed = parseWritingSheetPayload(result.structuredContent);
    if (!opts.applyParsed(parsed, targetEssayId)) {
      return;
    }
    wsSaveState = opts.handoffKind;
    setNotice(t(currentLang, opts.noticeKey), "warn");
    void fetchSourcesState(targetEssayId);
    if (canSendMessage) {
      try {
        await app.sendMessage({
          role: "user",
          content: [
            { type: "text", text: fmtWsHandoffMessage(currentLang, opts.handoffKind, targetEssayId) },
          ],
        });
      } catch {
        // Leave the notice visible so the student can continue in chat.
      }
    }
  } catch {
    if (mySaveSeq !== wsSaveSeq) {
      return;
    }
    updateWsChip("failed");
    setNotice(t(currentLang, opts.errorKey), "error");
  } finally {
    if (mySaveSeq === wsSaveSeq) {
      wsBusy = false;
      if (activeTab === "writing_sheet") {
        render();
      }
    }
  }
}

async function runWsSkip(): Promise<void> {
  wsSkipConfirmOpen = false;
  return runWsSubmission({
    action: "skip",
    errorKey: "ws.skipError",
    noticeKey: "ws.skippedHandoffReady",
    handoffKind: "skipped",
    applyParsed: (parsed, targetEssayId) => {
      if (!parsed || parsed.writing_sheet_status !== "skipped") {
        void fetchWritingSheetState(targetEssayId);
        return false;
      }
      wsPayload = parsed;
      return true;
    },
  });
}

async function runWsSaveAndDraft(): Promise<void> {
  const hadSkipConfirm = wsSkipConfirmOpen;
  wsSkipConfirmOpen = false;
  return runWsSubmission({
    action: "save",
    collectNotes: () => {
      const notes = collectWsNotesPayload();
      if (!notes.some((n) => n.text.trim().length > 0)) {
        setNotice(t(currentLang, "ws.saveEmptyError"), "warn");
        if (hadSkipConfirm && activeTab === "writing_sheet") {
          render();
        }
        return null;
      }
      return notes;
    },
    savingChip: "saving",
    stagedChip: "unsaved",
    errorKey: "ws.saveError",
    noticeKey: "ws.savedHandoffReady",
    handoffKind: "saved",
    applyParsed: (parsed) => {
      if (!parsed) {
        updateWsChip("failed");
        setNotice(t(currentLang, "ws.saveError"), "error");
        return false;
      }
      wsPayload = parsed;
      for (const pt of parsed.points) {
        wsDraftNotes.set(pt.section_id, pt.note_text);
      }
      return true;
    },
  });
}

function cancelDraftSearch(): void {
  if (draftSearchTimer !== null) {
    window.clearTimeout(draftSearchTimer);
    draftSearchTimer = null;
  }
}

function scheduleDraftSearch(query: string): void {
  draftQuery = query;
  cancelDraftSearch();
  const targetEssay = selectedEssayId ?? draftEssayId ?? currentPayload?.active_essay_id ?? undefined;
  draftSearchTimer = window.setTimeout(() => {
    draftSearchTimer = null;
    void fetchDraftState(targetEssay, { query: draftQuery, flaggedOnly: draftFlaggedOnly });
  }, DRAFT_SEARCH_DEBOUNCE_MS);
}

async function clearDraftModelContext(): Promise<void> {
  if (!canUpdateModelContext) {
    return;
  }
  try {
    await app.updateModelContext({ content: [] });
  } catch {
    // Ignore silently when host rejects empty context clear.
  }
}

async function syncDraftModelContext(sent: DraftSentenceView): Promise<void> {
  if (!canUpdateModelContext || draftPayload?.read_only) {
    return;
  }
  const isFiltered = draftPayload !== null && draftPayload.filter_mode !== "section";
  const effectiveMode: DraftDrawerMode = canSendMessage ? draftDrawerMode : "edit";
  const effectiveScope: DraftAskScope =
    isFiltered || effectiveMode === "edit" ? "sentence" : draftAskScope;
  const label =
    effectiveScope === "paragraph"
      ? `S${sent.section_index} P${sent.paragraph_index}`
      : effectiveScope === "section"
        ? `S${sent.section_index}`
        : `S${sent.section_index} P${sent.paragraph_index} #${sent.sentence_index}`;
  try {
    await app.updateModelContext({
      content: [
        {
          type: "text",
          text: buildDraftModelContextText(sent, draftEssayId, effectiveScope, draftPayload),
          _meta: {
            "com.google.antigravity/ui": {
              label: sanitizeSingleLine(label, MAX_ASK_LABEL_CHARS),
            },
          },
        },
      ],
    });
  } catch {
    // Silent background sync only.
  }
}

function resetDraftForEssaySwitch(): void {
  cancelDraftSearch();
  draftLoadSeq += 1;
  draftSaveSeq += 1;
  pendingDeferredRender = false;
  draftPayload = null;
  draftEssayId = null;
  draftSectionId = null;
  draftFlaggedOnly = false;
  draftQuery = "";
  draftLoading = false;
  draftSaving = false;
  draftSending = false;
  draftEditDirty = false;
  draftStale = false;
  draftSelectedKey = null;
  draftDrawerMode = canSendMessage ? "ask" : "edit";
  draftAskScope = "sentence";
  draftAskText = "";
  draftEditText = "";
  draftEditError = null;
  syncRefreshBtnDisabled();
  void clearDraftModelContext();
}

function closeDraftDrawer(): void {
  const prevKey = draftSelectedKey;
  draftSelectedKey = null;
  draftEditDirty = false;
  draftEditError = null;
  if (prevKey) {
    pendingFocusKey = `draft-sent:${prevKey.sectionId}:${prevKey.sentenceId}`;
  }
  void clearDraftModelContext();
  render();
}

async function fetchDraftState(
  essayId?: string,
  options: {
    sectionId?: string | null;
    flaggedOnly?: boolean;
    query?: string;
    keepEditError?: boolean;
    keepNotice?: boolean;
  } = {},
): Promise<void> {
  const mySeq = ++draftLoadSeq;
  const saveSeqAtStart = draftSaveSeq;
  const prevEssayId = draftEssayId;
  const hadPayload = draftPayload !== null;
  draftLoading = true;
  syncRefreshBtnDisabled();
  if (activeTab === "draft" && (!draftPayload || (essayId && draftEssayId !== essayId))) {
    render();
  }
  try {
    const args: Record<string, unknown> = {};
    if (essayId) {
      args.essay_id = essayId;
    }
    const reqSection = options.sectionId !== undefined ? options.sectionId : draftSectionId;
    if (reqSection) {
      args.section_id = reqSection;
    }
    const reqFlagged = options.flaggedOnly !== undefined ? options.flaggedOnly : draftFlaggedOnly;
    if (reqFlagged) {
      args.flagged_only = true;
    }
    const reqQuery = options.query !== undefined ? options.query : draftQuery;
    const cleanQuery = normalizeSingleLineEdit(reqQuery).trim();
    if (cleanQuery) {
      args.query = cleanQuery;
    }
    const result = await app.callServerTool({
      name: "essay_ui_draft_state",
      arguments: args,
    });
    if (mySeq !== draftLoadSeq || saveSeqAtStart !== draftSaveSeq) {
      return;
    }
    if (result.isError) {
      setNotice(t(currentLang, "draft.loadError"), "error");
      return;
    }
    const parsed = parseDraftPayload(result.structuredContent);
    if (!parsed) {
      setNotice(t(currentLang, "draft.loadError"), "error");
      return;
    }
    const prevReadOnly = Boolean(draftPayload?.read_only);
    const essayChanged = draftEssayId !== parsed.active_essay_id;
    const prevSelected = draftSelectedKey
      ? findSentenceInPayload(draftPayload, draftSelectedKey)
      : null;
    draftPayload = parsed;
    draftEssayId = parsed.active_essay_id;
    draftSectionId = parsed.selected_section_id;
    draftStale = false;
    if (essayChanged) {
      draftSelectedKey = null;
      draftAskText = "";
      draftEditText = "";
      draftEditDirty = false;
      if (!options.keepEditError) {
        draftEditError = null;
      }
      void clearDraftModelContext();
    } else if (draftSelectedKey) {
      const nextSelected = findSentenceInPayload(parsed, draftSelectedKey);
      if (!nextSelected || !isDraftSentenceInteractive(parsed, nextSelected)) {
        draftSelectedKey = null;
        draftEditDirty = false;
        if (options.keepEditError) {
          setNotice(t(currentLang, "draft.staleRefreshed"), "warn");
        } else {
          draftEditError = null;
        }
        void clearDraftModelContext();
      } else {
        const prevSig = prevSelected
          ? `${prevSelected.display_text}\n${prevSelected.notes.length}\n${prevSelected.citation_summary}`
          : "";
        const nextSig = `${nextSelected.display_text}\n${nextSelected.notes.length}\n${nextSelected.citation_summary}`;
        if (!prevReadOnly && parsed.read_only) {
          void clearDraftModelContext();
        } else if (prevSig !== nextSig && activeTab === "draft" && !parsed.read_only) {
          void syncDraftModelContext(nextSelected);
        }
        if (
          (draftDrawerMode === "edit" || !canSendMessage) &&
          !draftSaving &&
          !draftEditDirty &&
          !options.keepEditError
        ) {
          draftEditText = nextSelected.prose_text;
        }
      }
    }
    if (parsed.total_note_count === 0 && draftFlaggedOnly) {
      draftFlaggedOnly = false;
    }
    if (parsed.filter_mode === "section" && normalizeSingleLineEdit(draftQuery).trim() === "") {
      draftQuery = "";
    }
    if (!options.keepEditError && !options.keepNotice) {
      setNotice(null);
    }
  } catch {
    if (mySeq !== draftLoadSeq || saveSeqAtStart !== draftSaveSeq) {
      return;
    }
    setNotice(t(currentLang, "draft.loadError"), "error");
  } finally {
    if (mySeq === draftLoadSeq) {
      draftLoading = false;
      syncRefreshBtnDisabled();
      if (activeTab === "draft") {
        const sameEssayDisplayed = hadPayload && prevEssayId === draftEssayId;
        if (isImeComposing || (sameEssayDisplayed && isActivelyTypingInContent())) {
          pendingDeferredRender = true;
          renderChromeOnly();
        } else {
          render();
        }
      }
    }
  }
}

async function runDraftSaveEdit(): Promise<void> {
  if (
    !draftPayload ||
    !draftPayload.active_essay_id ||
    !draftSelectedKey ||
    draftSaving ||
    draftPayload.read_only
  ) {
    return;
  }
  const trimmed = draftEditText.trim();
  if (!trimmed) {
    return;
  }
  const saveEssayId = draftPayload.active_essay_id;
  const saveSectionId = draftSelectedKey.sectionId;
  const saveSentenceId = draftSelectedKey.sentenceId;
  const saveLoadSeq = draftLoadSeq;
  const mySaveSeq = ++draftSaveSeq;
  draftSaving = true;
  draftEditError = null;
  render();
  try {
    const result = await app.callServerTool({
      name: "essay_ui_draft_edit_sentence",
      arguments: {
        essay_id: saveEssayId,
        section_id: saveSectionId,
        sentence_id: saveSentenceId,
        expected_version: draftPayload.draft_version,
        text: trimmed,
      },
    });
    if (
      mySaveSeq !== draftSaveSeq ||
      draftEssayId !== saveEssayId ||
      saveLoadSeq !== draftLoadSeq
    ) {
      return;
    }
    const rawStructured = isRecord(result.structuredContent) ? result.structuredContent : null;
    if (result.isError || (rawStructured && rawStructured.ok === false)) {
      const code = rawStructured ? asString(rawStructured.error_code) : "";
      const summary = rawStructured ? asString(rawStructured.summary) : "";
      if (code === "stale-draft") {
        draftEditError = t(currentLang, "draft.staleRefreshed");
        await fetchDraftState(saveEssayId, { sectionId: saveSectionId, keepEditError: true });
        return;
      }
      draftEditError = summary || t(currentLang, "draft.saveError");
      return;
    }
    const parsed = parseDraftPayload(result.structuredContent);
    if (parsed) {
      draftPayload = parsed;
      draftEssayId = parsed.active_essay_id;
      draftSectionId = parsed.selected_section_id;
      draftStale = false;
      draftEditDirty = false;
      if (parsed.filter_mode === "section") {
        draftQuery = parsed.query;
        draftFlaggedOnly = false;
      }
      if (
        draftSelectedKey !== null &&
        draftSelectedKey.sectionId === saveSectionId &&
        draftSelectedKey.sentenceId === saveSentenceId
      ) {
        const updatedSent = findSentenceInPayload(parsed, {
          sectionId: saveSectionId,
          sentenceId: saveSentenceId,
        });
        if (updatedSent) {
          draftEditText = updatedSent.prose_text;
          if (activeTab === "draft" && !parsed.read_only) {
            void syncDraftModelContext(updatedSent);
          }
        }
      }
      draftEditError = null;
      void fetchSourcesState(saveEssayId);
    } else {
      draftEditDirty = false;
      await fetchDraftState(saveEssayId, { sectionId: saveSectionId });
    }
  } catch {
    if (
      mySaveSeq !== draftSaveSeq ||
      draftEssayId !== saveEssayId ||
      saveLoadSeq !== draftLoadSeq
    ) {
      return;
    }
    draftEditError = t(currentLang, "draft.saveError");
  } finally {
    if (mySaveSeq === draftSaveSeq) {
      draftSaving = false;
      syncRefreshBtnDisabled();
      if (activeTab === "draft") {
        render();
      }
    }
  }
}

async function runDraftSendAsk(): Promise<void> {
  if (
    !draftPayload ||
    !draftPayload.active_essay_id ||
    !draftSelectedKey ||
    !canSendMessage ||
    draftSending ||
    draftPayload.read_only
  ) {
    return;
  }
  const sent = findSentenceInPayload(draftPayload, draftSelectedKey);
  const instruction = draftAskText.trim();
  if (!sent || !instruction) {
    return;
  }
  const effectiveScope: DraftAskScope =
    draftPayload.filter_mode !== "section" ? "sentence" : draftAskScope;
  draftSending = true;
  render();
  try {
    await app.sendMessage({
      role: "user",
      content: [
        {
          type: "text",
          text: buildDraftAskMessage(
            currentLang,
            draftPayload.active_essay_id,
            sent,
            effectiveScope,
            instruction,
          ),
        },
      ],
    });
    draftAskText = "";
  } catch {
    setNotice(t(currentLang, "draft.sendError"), "error");
  } finally {
    draftSending = false;
    if (activeTab === "draft") {
      render();
    }
  }
}

async function runDraftStageAction(kind: "review" | "export"): Promise<void> {
  if (
    !draftPayload ||
    !draftPayload.active_essay_id ||
    !canSendMessage ||
    draftSending ||
    draftPayload.read_only
  ) {
    return;
  }
  const message =
    kind === "review"
      ? buildDraftReviewMessage(currentLang, draftPayload.active_essay_id)
      : buildDraftExportMessage(currentLang, draftPayload.active_essay_id);
  draftSending = true;
  render();
  try {
    await app.sendMessage({
      role: "user",
      content: [{ type: "text", text: message }],
    });
  } catch {
    setNotice(t(currentLang, "draft.sendError"), "error");
  } finally {
    draftSending = false;
    if (activeTab === "draft") {
      render();
    }
  }
}

function render(): void {
  pendingDeferredRender = false;
  renderChromeOnly();

  const savedTextFocus = captureActiveTextFocus();

  isImeComposing = false;
  contentEl.textContent = "";
  wsStatusChipEl = null;

  if (activeTab === "draft") {
    if (currentPayload) {
      const essayHeader = renderEssayHeader(currentPayload);
      if (essayHeader) {
        contentEl.appendChild(essayHeader);
      }
    }
    const { root, liveStatusText } = renderDraftTab({
      lang: currentLang,
      payload: draftPayload,
      selectedKey: draftSelectedKey,
      drawerMode: draftDrawerMode,
      askScope: draftAskScope,
      askText: draftAskText,
      editText: draftEditText,
      editError: draftEditError,
      searchInputValue: draftQuery,
      flaggedOnly: draftFlaggedOnly,
      isLoading: draftLoading,
      isSaving: draftSaving,
      isSending: draftSending,
      canSendMessage,
      createSelectChevron: () => createChevron("select-chevron", 14, 1.6),
      onSelectSection: (sectionId, focusKey) => {
        cancelDraftSearch();
        draftQuery = "";
        draftFlaggedOnly = false;
        draftSectionId = sectionId;
        draftSelectedKey = null;
        draftEditDirty = false;
        draftEditError = null;
        pendingFocusKey = focusKey ?? "draft-section-select";
        void clearDraftModelContext();
        const targetEssay = selectedEssayId ?? draftEssayId ?? currentPayload?.active_essay_id ?? undefined;
        void fetchDraftState(targetEssay, { sectionId, flaggedOnly: false, query: "" });
      },
      onSearchInput: (query) => {
        draftQuery = query;
        if (isImeComposing) {
          cancelDraftSearch();
          return;
        }
        scheduleDraftSearch(query);
      },
      onToggleFlagged: (flagged) => {
        cancelDraftSearch();
        draftFlaggedOnly = flagged;
        pendingFocusKey = "draft-flagged-check";
        const targetEssay = selectedEssayId ?? draftEssayId ?? currentPayload?.active_essay_id ?? undefined;
        void fetchDraftState(targetEssay, { flaggedOnly: flagged, query: draftQuery });
      },
      onStageAction: (kind) => {
        void runDraftStageAction(kind);
      },
      onSelectSentence: (sent, fromKeyboard = false) => {
        if (draftPayload && !isDraftSentenceInteractive(draftPayload, sent)) {
          return;
        }
        draftSelectedKey = { sectionId: sent.section_id, sentenceId: sent.sentence_id };
        draftEditText = sent.prose_text;
        draftEditDirty = false;
        draftEditError = null;
        const effectiveMode: DraftDrawerMode = canSendMessage ? draftDrawerMode : "edit";
        if (fromKeyboard) {
          pendingFocusKey = draftPayload?.read_only
            ? "draft-drawer-close"
            : effectiveMode === "ask"
              ? "draft-ask-input"
              : "draft-edit-textarea";
        } else {
          pendingFocusKey = `draft-sent:${sent.section_id}:${sent.sentence_id}`;
        }
        if (!draftPayload?.read_only) {
          void syncDraftModelContext(sent);
        }
        render();
        ensureSelectedDraftSentenceVisible();
      },
      onCloseDrawer: () => {
        closeDraftDrawer();
      },
      onChangeDrawerMode: (mode) => {
        if (draftDrawerMode === mode) {
          return;
        }
        draftDrawerMode = mode;
        draftEditDirty = false;
        draftEditError = null;
        pendingFocusKey = mode === "ask" ? "draft-mode-ask" : "draft-mode-edit";
        if (draftSelectedKey) {
          const sent = findSentenceInPayload(draftPayload, draftSelectedKey);
          if (sent) {
            if (mode === "edit") {
              draftEditText = sent.prose_text;
            }
            if (!draftPayload?.read_only) {
              void syncDraftModelContext(sent);
            }
          }
        }
        render();
        ensureSelectedDraftSentenceVisible();
      },
      onChangeAskScope: (scope) => {
        draftAskScope = scope;
        pendingFocusKey = "draft-scope-select";
        if (draftSelectedKey) {
          const sent = findSentenceInPayload(draftPayload, draftSelectedKey);
          if (sent && !draftPayload?.read_only) {
            void syncDraftModelContext(sent);
          }
        }
        render();
      },
      onAskInput: (text) => {
        draftAskText = text;
      },
      onSendAsk: () => {
        void runDraftSendAsk();
      },
      onEditInput: (text) => {
        draftEditText = text;
        draftEditDirty = true;
      },
      onSaveEdit: () => {
        void runDraftSaveEdit();
      },
    });
    contentEl.appendChild(root);
    announceStatus(liveStatusText);
    if (!restorePendingFocus()) {
      restoreActiveTextFocus(savedTextFocus);
    }
    return;
  }

  announceStatus("");

  if (activeTab === "writing_sheet") {
    const shouldRestoreFocus = Boolean(
      pendingFocusKey?.startsWith("trash-") || pendingFocusKey?.startsWith("ws-skip-"),
    );
    if (!shouldRestoreFocus) {
      pendingFocusKey = null;
    }
    if (currentPayload) {
      const essayHeader = renderEssayHeader(currentPayload);
      if (essayHeader) {
        contentEl.appendChild(essayHeader);
      }
    }
    const { root, statusChipEl } = renderWritingSheetTab({
      lang: currentLang,
      payload: wsPayload,
      draftNotes: wsDraftNotes,
      openExcerptByPoint: wsOpenExcerptByPoint,
      saveState: wsSaveState,
      isLoading: wsLoading,
      isBusy: wsBusy,
      canSendMessage,
      skipConfirmOpen: wsSkipConfirmOpen,
      onNoteInput: () => {
        scheduleWsAutoSave();
      },
      onToggleSkipConfirm: (open) => {
        if (wsBusy) {
          return;
        }
        wsSkipConfirmOpen = open;
        pendingFocusKey = open ? "ws-skip-cancel-btn" : "ws-skip-btn";
        render();
      },
      onConfirmSkip: () => {
        if (wsBusy) {
          return;
        }
        wsSkipConfirmOpen = false;
        pendingFocusKey = "ws-skip-btn";
        void runWsSkip();
      },
      onSaveAndDraft: () => {
        void runWsSaveAndDraft();
      },
    });
    wsStatusChipEl = statusChipEl;
    contentEl.appendChild(root);
    if (!(shouldRestoreFocus && restorePendingFocus())) {
      restoreActiveTextFocus(savedTextFocus);
    }
    return;
  }

  if (!currentPayload) {
    contentEl.appendChild(
      el(
        "div",
        "empty-state",
        isLoading
          ? activeTab === "progress"
            ? t(currentLang, "empty.loadingProgress")
            : t(currentLang, "empty.loadingSources")
          : activeTab === "progress"
            ? t(currentLang, "empty.waitingProgress")
            : t(currentLang, "empty.waitingSources"),
      ),
    );
    restorePendingFocus();
    return;
  }

  const essayHeader = renderEssayHeader(currentPayload);
  if (essayHeader) {
    contentEl.appendChild(essayHeader);
  }

  if (activeTab === "progress") {
    contentEl.appendChild(renderProgressTab(currentPayload));
    restorePendingFocus();
    centerSelectedFlowItem();
    return;
  }

  if (currentPayload.sources.length === 0) {
    contentEl.appendChild(
      el(
        "div",
        "empty-state",
        currentPayload.empty_reason
          ? localizeKnownText(currentLang, currentPayload.empty_reason)
          : t(currentLang, "empty.noSources"),
      ),
    );
    restorePendingFocus();
    return;
  }

  const filtered =
    activeFilter === "all"
      ? currentPayload.sources
      : currentPayload.sources.filter((card) => card.status === activeFilter);

  if (filtered.length === 0) {
    contentEl.appendChild(el("div", "empty-state", t(currentLang, "empty.noFilterMatch")));
    restorePendingFocus();
    return;
  }

  const list = el("div", "card-list");
  for (const card of filtered) {
    list.appendChild(renderSourceCard(card, currentPayload));
  }
  contentEl.appendChild(list);
  restorePendingFocus();
}

function applyParsedPayload(parsed: SourcesViewPayload): void {
  const prevEssayId = currentPayload?.active_essay_id ?? null;
  const prevPhase = currentPayload?.phase ?? "";
  const sameEssay = Boolean(
    prevEssayId && parsed.active_essay_id && prevEssayId === parsed.active_essay_id,
  );
  currentPayload = parsed;
  currentLang = parsed.ui_language;
  if (parsed.active_essay_id) {
    selectedEssayId = parsed.active_essay_id;
  }
  if (
    !trashInFlight &&
    trashConfirmOpenForEssayId !== null &&
    (!sameEssay || !parsed.can_trash_archived)
  ) {
    trashConfirmOpenForEssayId = null;
  }

  if (sameEssay && isActivelyTypingInContent()) {
    renderChromeOnly();
    if (draftEssayId && parsed.active_essay_id === draftEssayId) {
      draftStale = true;
    }
    if (wsEssayId && parsed.active_essay_id === wsEssayId) {
      wsStale = true;
    }
    return;
  }

  setNotice(null);

  if (wsEssayId && parsed.active_essay_id && parsed.active_essay_id !== wsEssayId) {
    resetWsForEssaySwitch();
    if (activeTab === "writing_sheet") {
      void fetchWritingSheetState(parsed.active_essay_id);
    }
  } else if (
    wsPayload &&
    parsed.active_essay_id === wsEssayId &&
    (!wsPayload.plan_approved || (prevPhase && parsed.phase !== prevPhase))
  ) {
    wsStale = true;
    if (activeTab === "writing_sheet" && wsSaveState !== "unsaved" && !isActivelyTypingInContent()) {
      void fetchWritingSheetState(parsed.active_essay_id ?? undefined);
    }
  }

  if (draftEssayId && parsed.active_essay_id && parsed.active_essay_id !== draftEssayId) {
    resetDraftForEssaySwitch();
  }

  render();

  if (activeTab === "draft") {
    void fetchDraftState(parsed.active_essay_id ?? undefined);
  } else if (draftEssayId && parsed.active_essay_id === draftEssayId) {
    draftStale = true;
    draftLoadSeq += 1;
    draftLoading = false;
    syncRefreshBtnDisabled();
  }
}

async function fetchSourcesState(
  essayId?: string,
  options: { isManualSwitch?: boolean; keepNotice?: boolean } = {},
): Promise<void> {
  const mySeq = ++requestSeq;
  const prevEssayId = currentPayload?.active_essay_id ?? null;
  if (options.isManualSwitch) {
    manualSwitchSeq = mySeq;
    if (essayId) {
      selectedEssayId = essayId;
    }
  }
  isLoading = true;
  syncRefreshBtnDisabled();
  try {
    const args: Record<string, unknown> = {};
    if (essayId) {
      args.essay_id = essayId;
    }
    const result = await app.callServerTool({
      name: "essay_ui_sources_state",
      arguments: args,
    });
    if (mySeq !== requestSeq) {
      return;
    }
    if (result.isError) {
      setNotice(t(currentLang, "notice.loadErrorRetry"), "error");
      return;
    }
    const parsed = parsePayload(result.structuredContent);
    if (parsed) {
      currentPayload = parsed;
      currentLang = parsed.ui_language;
      if (parsed.active_essay_id) {
        selectedEssayId = parsed.active_essay_id;
      } else if (essayId) {
        selectedEssayId = essayId;
      }
      if (
        !trashInFlight &&
        trashConfirmOpenForEssayId !== null &&
        (parsed.active_essay_id !== trashConfirmOpenForEssayId || !parsed.can_trash_archived)
      ) {
        trashConfirmOpenForEssayId = null;
      }
      if (!options.keepNotice) {
        setNotice(null);
      }
    } else {
      setNotice(t(currentLang, "notice.loadErrorRetry"), "error");
    }
  } catch {
    if (mySeq !== requestSeq) {
      return;
    }
    setNotice(t(currentLang, "notice.loadErrorRetry"), "error");
  } finally {
    if (manualSwitchSeq === mySeq) {
      manualSwitchSeq = null;
    }
    if (mySeq === requestSeq) {
      isLoading = false;
      const sameEssay = Boolean(
        prevEssayId &&
          currentPayload?.active_essay_id &&
          prevEssayId === currentPayload.active_essay_id,
      );
      if (!options.isManualSwitch && sameEssay && isActivelyTypingInContent()) {
        renderChromeOnly();
      } else {
        render();
      }
    }
  }
}

document.addEventListener("click", (event) => {
  const target = event.target;
  if (target instanceof Node) {
    const wraps = document.querySelectorAll('.verify-proof-wrap[data-pinned="true"]');
    for (const node of wraps) {
      if (node instanceof HTMLElement && !node.contains(target)) {
        delete node.dataset.pinned;
        const btn = node.querySelector(".verify-pill-btn");
        if (btn) {
          btn.setAttribute("aria-expanded", "false");
        }
      }
    }
  }
});

document.addEventListener("keydown", (event) => {
  if (event.key !== "Escape") {
    return;
  }
  if (event.isComposing || event.keyCode === 229 || isImeComposing) {
    return;
  }
  if (trashConfirmOpenForEssayId !== null && !trashInFlight) {
    event.preventDefault();
    trashConfirmOpenForEssayId = null;
    pendingFocusKey = "trash-archived-btn";
    render();
    return;
  }
  if (activeTab === "writing_sheet" && wsSkipConfirmOpen && !wsBusy) {
    event.preventDefault();
    wsSkipConfirmOpen = false;
    pendingFocusKey = "ws-skip-btn";
    render();
    return;
  }
  if (activeTab === "draft" && draftSelectedKey !== null) {
    event.preventDefault();
    closeDraftDrawer();
    return;
  }
  const active = document.activeElement;
  const proofWraps = document.querySelectorAll<HTMLElement>(".verify-proof-wrap");
  let dismissedAnyProof = false;
  for (const wrap of proofWraps) {
    const isPinned = wrap.dataset.pinned === "true";
    const pillBtn = wrap.querySelector<HTMLElement>(".verify-pill-btn");
    const isExpanded = pillBtn?.getAttribute("aria-expanded") === "true";
    const isActiveInside = active instanceof Node && wrap.contains(active);
    let isHovered = false;
    let isFocusWithin = false;
    try {
      isHovered = wrap.matches(":hover");
    } catch {
      isHovered = false;
    }
    try {
      isFocusWithin = wrap.matches(":focus-within");
    } catch {
      isFocusWithin = isActiveInside;
    }
    if (isPinned || isHovered || isFocusWithin || isActiveInside || isExpanded) {
      delete wrap.dataset.pinned;
      wrap.dataset.dismissed = "true";
      if (pillBtn) {
        pillBtn.setAttribute("aria-expanded", "false");
        if (isActiveInside && active !== pillBtn) {
          pillBtn.focus();
        }
      }
      dismissedAnyProof = true;
    }
  }
  if (dismissedAnyProof) {
    event.preventDefault();
  }
});

function switchSelectedEssay(targetEssayId: string): void {
  if (trashInFlight) {
    return;
  }
  const cleaned = targetEssayId.trim();
  if (!cleaned) {
    return;
  }
  resetTrashState();
  selectedEssayId = cleaned;
  flowSelection = null;
  selectedEventId = null;
  resetWsForEssaySwitch();
  resetDraftForEssaySwitch();
  renderProjectSelect(currentPayload);
  void fetchSourcesState(cleaned, { isManualSwitch: true });
  if (activeTab === "writing_sheet") {
    void fetchWritingSheetState(cleaned);
  } else if (activeTab === "draft") {
    void fetchDraftState(cleaned);
  }
}

projectSelect.addEventListener("change", () => {
  const selectedModule = projectSelect.value.trim();
  if (!selectedModule || !currentPayload) {
    return;
  }
  const { groups } = groupProjectsByModule(currentPayload.projects);
  const group = groups.find((g) => g.module === selectedModule);
  if (group) {
    switchSelectedEssay(group.defaultVersion.essay_id);
  }
});

versionSelect.addEventListener("change", () => {
  const selected = versionSelect.value.trim();
  if (selected) {
    switchSelectedEssay(selected);
  }
});

function switchTab(nextTab: TabKey): void {
  if (activeTab === nextTab) {
    return;
  }
  cancelDraftSearch();
  const prevTab = activeTab;
  activeTab = nextTab;
  if (!trashInFlight) {
    setNotice(null);
  }
  if (prevTab === "writing_sheet") {
    wsSkipConfirmOpen = false;
  }
  if (prevTab === "draft" && nextTab !== "draft") {
    void clearDraftModelContext();
  }
  const targetEssay = selectedEssayId ?? currentPayload?.active_essay_id ?? undefined;
  if (nextTab === "writing_sheet") {
    if (wsStale || !wsPayload || wsEssayId !== (targetEssay ?? null)) {
      void fetchWritingSheetState(targetEssay);
    } else {
      render();
    }
  } else if (nextTab === "draft") {
    if (draftStale || !draftPayload || draftEssayId !== (targetEssay ?? null)) {
      void fetchDraftState(targetEssay);
    } else {
      const stillSelected = findSentenceInPayload(draftPayload, draftSelectedKey);
      if (stillSelected && !draftPayload.read_only) {
        void syncDraftModelContext(stillSelected);
      } else {
        void clearDraftModelContext();
      }
      render();
    }
  } else {
    render();
  }
}

tabSourcesBtn.addEventListener("click", () => {
  switchTab("sources");
});

tabProgressBtn.addEventListener("click", () => {
  switchTab("progress");
});

tabWritingSheetBtn.addEventListener("click", () => {
  switchTab("writing_sheet");
});

tabDraftBtn.addEventListener("click", () => {
  switchTab("draft");
});

const tabOrder: ReadonlyArray<{ key: TabKey; btn: HTMLButtonElement }> = [
  { key: "progress", btn: tabProgressBtn },
  { key: "sources", btn: tabSourcesBtn },
  { key: "writing_sheet", btn: tabWritingSheetBtn },
  { key: "draft", btn: tabDraftBtn },
];

for (let i = 0; i < tabOrder.length; i += 1) {
  const entry = tabOrder[i];
  entry.btn.addEventListener("keydown", (event) => {
    let nextIdx: number | null = null;
    if (event.key === "ArrowRight") {
      nextIdx = (i + 1) % tabOrder.length;
    } else if (event.key === "ArrowLeft") {
      nextIdx = (i - 1 + tabOrder.length) % tabOrder.length;
    } else if (event.key === "Home") {
      nextIdx = 0;
    } else if (event.key === "End") {
      nextIdx = tabOrder.length - 1;
    }
    if (nextIdx !== null) {
      event.preventDefault();
      const next = tabOrder[nextIdx];
      switchTab(next.key);
      next.btn.focus();
    }
  });
}

refreshBtn.addEventListener("click", () => {
  if (trashInFlight) {
    return;
  }
  resetTrashState();
  wsSkipConfirmOpen = false;
  const targetEssay = selectedEssayId ?? currentPayload?.active_essay_id ?? undefined;
  void fetchSourcesState(targetEssay);
  if (activeTab === "writing_sheet") {
    void fetchWritingSheetState(targetEssay);
  } else if (activeTab === "draft") {
    void fetchDraftState(targetEssay);
  }
});

let pendingEssayId: string | undefined;

app.ontoolinput = (params) => {
  const args = isRecord(params?.arguments) ? params.arguments : null;
  const hinted = args ? asOptString(args.essay_id) : null;
  if (hinted) {
    pendingEssayId = hinted;
  }
  if (!currentPayload) {
    isLoading = true;
    render();
  }
};

app.ontoolresult = (result) => {
  if (manualSwitchSeq !== null) {
    pendingEssayId = undefined;
    return;
  }
  const parsed = parsePayload(result.structuredContent);
  if (parsed) {
    pendingEssayId = undefined;
    requestSeq += 1;
    isLoading = false;
    applyParsedPayload(parsed);
  } else {
    const structured = isRecord(result.structuredContent) ? result.structuredContent : null;
    const hinted = (structured ? asOptString(structured.essay_id) : null) ?? pendingEssayId;
    pendingEssayId = undefined;
    const targetEssay =
      hinted ?? selectedEssayId ?? currentPayload?.active_essay_id ?? undefined;
    void fetchSourcesState(targetEssay);
    if (wsEssayId && targetEssay && targetEssay !== wsEssayId) {
      resetWsForEssaySwitch();
      if (activeTab === "writing_sheet") {
        void fetchWritingSheetState(targetEssay);
      }
    } else if (!wsEssayId || !targetEssay || targetEssay === wsEssayId) {
      wsStale = true;
      if (
        activeTab === "writing_sheet" &&
        wsSaveState !== "unsaved" &&
        !isActivelyTypingInContent()
      ) {
        void fetchWritingSheetState(targetEssay);
      }
    }
    if (draftEssayId && targetEssay && targetEssay !== draftEssayId) {
      resetDraftForEssaySwitch();
      if (activeTab === "draft") {
        void fetchDraftState(targetEssay);
      }
    } else if (activeTab === "draft") {
      if (isActivelyTypingInContent()) {
        draftStale = true;
      } else {
        void fetchDraftState(targetEssay);
      }
    } else if (!draftEssayId || !targetEssay || targetEssay === draftEssayId) {
      draftStale = true;
      draftLoadSeq += 1;
      draftLoading = false;
      syncRefreshBtnDisabled();
    }
  }
};

app.onhostcontextchanged = (ctx) => {
  if (ctx.theme) {
    applyDocumentTheme(ctx.theme);
  }
  if (ctx.styles?.variables) {
    applyHostStyleVariables(ctx.styles.variables);
  }
  if (ctx.locale && !currentPayload) {
    const nextLang = normalizeUiLang(ctx.locale);
    if (nextLang !== currentLang) {
      currentLang = nextLang;
      applyChromeI18n();
      render();
    }
  }
};

async function start(): Promise<void> {
  render();
  try {
    await app.connect();
    const ctx = app.getHostContext();
    if (ctx?.theme) {
      applyDocumentTheme(ctx.theme);
    }
    if (ctx?.styles?.variables) {
      applyHostStyleVariables(ctx.styles.variables);
    }
    if (ctx?.locale && !currentPayload) {
      currentLang = normalizeUiLang(ctx.locale);
      applyChromeI18n();
    }
    canUpdateModelContext = Boolean(app.getHostCapabilities()?.updateModelContext);
    canSendMessage = Boolean(app.getHostCapabilities()?.message);
    if (!canSendMessage) {
      draftDrawerMode = "edit";
    }
    render();
    if (!currentPayload) {
      await fetchSourcesState();
    }
  } catch {
    setNotice(t(currentLang, "notice.loadError"), "error");
    render();
  }
}

void start();
