import { type UiLang, fmtReviewerMetaLine, localizeKnownText, t } from "./i18n";

export type ProgressViewMode = "flow" | "timeline";
export type FlowNodeId = "you" | "writer" | "fact_check" | "reviewer" | "final";
export type ActiveFlowEdgeId =
  | "you_to_writer"
  | "writer_to_fact_check"
  | "fact_check_to_reviewer"
  | "reviewer_to_writer"
  | "reviewer_to_final";
export type ActivityTone = "neutral" | "info" | "ok" | "warn" | "danger";
export type FlowSelection = { kind: "node"; id: FlowNodeId } | { kind: "edge"; id: string };

export interface ProgressRoleSummary {
  role_id: "you" | "writer" | "fact_check" | "reviewer";
  status_label: string;
  tone: ActivityTone;
}

export interface ProgressFlowEdge {
  edge_id: string;
  label: string;
  active: boolean;
}

export interface ProgressTimelineEvent {
  event_id: string;
  kind: string;
  sender_role: "you" | "writer" | "fact_check" | "reviewer";
  recipient_role: FlowNodeId;
  title: string;
  timestamp: string;
  status_label: string;
  tone: ActivityTone;
  draft_is_current: boolean;
}

export interface ProgressActivitySnapshot {
  roles: ReadonlyArray<ProgressRoleSummary>;
  flow_edges: ReadonlyArray<ProgressFlowEdge>;
  events: ReadonlyArray<ProgressTimelineEvent>;
  readiness: {
    is_ready: boolean;
    headline: string;
    status_label: string;
    tone: ActivityTone;
    deliverables: ReadonlyArray<{ filename: string }>;
  };
  latest_draft_number: number | null;
  empty_reason: string | null;
}

interface FlowNodeSpec {
  id: FlowNodeId;
  tooltip: string;
  status: string;
  tone: ActivityTone;
  meta?: string;
  nextEdge?: ActiveFlowEdgeId;
}

const SVG_NS = "http://www.w3.org/2000/svg";
const MONTHS_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"] as const;

export function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function makeConnectorSvg(
  cls: string,
  viewBox: string,
  pathD: string,
  pathCls: string,
  headD: string,
  headCls: string,
  preserveAspectRatio?: string,
): SVGSVGElement {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("class", cls);
  svg.setAttribute("viewBox", viewBox);
  svg.setAttribute("fill", "none");
  svg.setAttribute("aria-hidden", "true");
  if (preserveAspectRatio) svg.setAttribute("preserveAspectRatio", preserveAspectRatio);
  for (const [d, c] of [[pathD, pathCls], [headD, headCls]]) {
    const p = document.createElementNS(SVG_NS, "path");
    p.setAttribute("class", c);
    p.setAttribute("d", d);
    svg.appendChild(p);
  }
  return svg;
}

export function resolveActiveFlowEdge(
  phase: string,
  readOnly: boolean,
  activity: ProgressActivitySnapshot,
): ActiveFlowEdgeId | null {
  const upper = phase.trim().toUpperCase();
  if (readOnly || upper === "COMPLETE") return null;
  const events = activity.events;
  const latestEvent = events.length > 0 ? events[events.length - 1] : null;
  const latestReview = [...events].reverse().find((ev) => ev.kind === "review_round") ?? null;

  if (
    upper === "COMPILE" ||
    activity.readiness.is_ready ||
    (latestReview?.draft_is_current && latestReview.recipient_role === "final")
  ) {
    return "reviewer_to_final";
  }
  if (latestReview?.draft_is_current && latestReview.recipient_role === "writer") {
    return "reviewer_to_writer";
  }
  if (upper === "VERIFY_AND_REVISE") {
    if (latestEvent?.kind === "fact_check_passed") return "fact_check_to_reviewer";
    if (latestEvent?.kind === "fact_check_issues" || latestEvent?.kind === "draft_saved") {
      return "writer_to_fact_check";
    }
    return activity.flow_edges.some((e) => e.edge_id === "reviewer_to_writer" && e.active)
      ? "reviewer_to_writer"
      : "fact_check_to_reviewer";
  }
  if (latestEvent?.kind === "fact_check_passed") return "fact_check_to_reviewer";
  if (
    activity.latest_draft_number !== null ||
    events.some((e) => e.kind === "draft_saved" || e.kind === "fact_check_issues")
  ) {
    return "writer_to_fact_check";
  }
  if (
    upper === "INGEST_CONTRACT" ||
    upper === "EVIDENCE_GRAPH" ||
    upper === "MICRO_SHEET_AND_DRAFTING" ||
    events.length > 0
  ) {
    return "you_to_writer";
  }
  return null;
}

export function formatTimelineClock(rawTs: string, lang: UiLang): string {
  const cleaned = rawTs.trim();
  if (!cleaned) return "";
  const parsed = new Date(cleaned);
  if (Number.isNaN(parsed.getTime())) return "";
  const clock = `${String(parsed.getHours()).padStart(2, "0")}:${String(parsed.getMinutes()).padStart(2, "0")}`;
  const now = new Date();
  const isToday =
    parsed.getFullYear() === now.getFullYear() &&
    parsed.getMonth() === now.getMonth() &&
    parsed.getDate() === now.getDate();
  if (isToday) {
    return lang === "en"
      ? `${t(lang, "progress.todayLabel")}, ${clock}`
      : `${t(lang, "progress.todayLabel")} ${clock}`;
  }
  if (lang === "zh-HK" || lang === "zh-CN") {
    return `${parsed.getMonth() + 1}月${parsed.getDate()}日 ${clock}`;
  }
  return `${String(parsed.getDate()).padStart(2, "0")} ${MONTHS_EN[parsed.getMonth()] ?? ""}, ${clock}`;
}

export function buildProgressViewBar(options: {
  lang: UiLang;
  viewMode: ProgressViewMode;
  liveActive: boolean;
  onSelectView: (mode: ProgressViewMode, focusKey: string) => void;
}): HTMLElement {
  const bar = el("div", "progress-view-bar");
  const segmented = el("div", "segmented-control");
  segmented.setAttribute("role", "group");
  segmented.setAttribute("aria-label", t(options.lang, "progress.viewSwitcherAria"));
  for (const [mode, labelKey] of [
    ["flow", "progress.viewFlow"],
    ["timeline", "progress.viewTimeline"],
  ] as const) {
    const focusKey = `progress-view:${mode}`;
    const btn = el("button", "segmented-btn", t(options.lang, labelKey));
    btn.type = "button";
    btn.dataset.progressView = mode;
    btn.dataset.focusKey = focusKey;
    btn.setAttribute("aria-pressed", String(options.viewMode === mode));
    btn.addEventListener("click", () => options.onSelectView(mode, focusKey));
    segmented.appendChild(btn);
  }
  bar.appendChild(segmented);
  if (options.liveActive) {
    const live = el("span", "live-indicator");
    const dot = el("span", "status-dot status-dot-current");
    dot.setAttribute("aria-hidden", "true");
    live.appendChild(dot);
    live.appendChild(el("span", "live-indicator-label", t(options.lang, "progress.live")));
    bar.appendChild(live);
  }
  return bar;
}

function buildForwardConnector(
  edgeId: ActiveFlowEdgeId,
  isActive: boolean,
  isCompleted: boolean,
): HTMLElement {
  const wrap = el("div", `flow-conn flow-conn-${edgeId}`);
  wrap.setAttribute("aria-hidden", "true");
  const suffix = isActive ? "flow-edge-accent" : isCompleted ? "flow-edge-done" : "";
  const pathCls = ["flow-edge-path", isActive ? "flow-edge-path-active" : "", suffix].filter(Boolean).join(" ");
  const headCls = ["flow-arrow-head", suffix].filter(Boolean).join(" ");
  wrap.appendChild(makeConnectorSvg("flow-arrow-wide", "0 0 28 16", "M2 8 H22", pathCls, "M18 4 L24 8 L18 12", headCls));
  wrap.appendChild(makeConnectorSvg("flow-arrow-narrow", "0 0 16 18", "M8 2 V13", pathCls, "M4 10 L8 15 L12 10", headCls));
  return wrap;
}

function buildRevisionLoopElements(
  lang: UiLang,
  loopEdge: ProgressFlowEdge | undefined,
  loopIsActive: boolean,
  selection: FlowSelection,
  onSelect: (next: FlowSelection, focusKey: string) => void,
): HTMLElement[] {
  const pathCls = loopIsActive
    ? "flow-edge-path flow-edge-path-active flow-edge-flag"
    : "flow-edge-path flow-edge-flag";
  const headCls = "flow-arrow-head flow-edge-flag";

  const wideLane = el("div", "flow-loop-wide-lane");
  wideLane.setAttribute("aria-hidden", "true");
  wideLane.appendChild(
    makeConnectorSvg("flow-loop-svg-wide", "0 0 400 28", "M 382 2 C 382 24, 18 24, 18 5", pathCls, "M 13 10 L 18 3 L 23 10", headCls, "none"),
  );

  const narrowLane = el("div", "flow-loop-narrow-lane");
  narrowLane.setAttribute("aria-hidden", "true");
  narrowLane.appendChild(
    makeConnectorSvg("flow-loop-svg-narrow", "0 0 34 200", "M 2 184 C 28 184, 28 16, 6 16", pathCls, "M 11 11 L 4 16 L 11 21", headCls, "none"),
  );

  const loopSelected = selection.kind === "edge" && selection.id === "reviewer_to_writer";
  const loopFocusKey = "edge:reviewer_to_writer";
  const loopLabelText = loopEdge?.label ? localizeKnownText(lang, loopEdge.label) : t(lang, "stepper.sentBackToWriter");
  const loopBtnWrap = el("div", "flow-loop-btn-wrap");
  const loopBtn = el(
    "button",
    loopSelected ? "flow-loop-btn flow-loop-btn-selected" : "flow-loop-btn",
    `↩ ${t(lang, "stepper.sentBackToWriter")} — ${loopLabelText}`,
  );
  loopBtn.type = "button";
  loopBtn.dataset.edgeId = "reviewer_to_writer";
  loopBtn.dataset.focusKey = loopFocusKey;
  loopBtn.setAttribute("aria-pressed", String(loopSelected));
  loopBtn.setAttribute("aria-label", `${t(lang, "progress.revisionLoopAria")}: ${loopLabelText}`);
  loopBtn.addEventListener("click", () => onSelect({ kind: "edge", id: "reviewer_to_writer" }, loopFocusKey));
  loopBtnWrap.appendChild(loopBtn);
  return [wideLane, narrowLane, loopBtnWrap];
}

function buildFlowNodeButton(
  lang: UiLang,
  node: FlowNodeSpec,
  isSelected: boolean,
  onSelect: (next: FlowSelection, focusKey: string) => void,
): HTMLButtonElement {
  const focusKey = `node:${node.id}`;
  const btn = el(
    "button",
    isSelected ? `flow-node flow-cell-${node.id} flow-node-selected` : `flow-node flow-cell-${node.id}`,
  );
  btn.type = "button";
  btn.dataset.nodeId = node.id;
  btn.dataset.focusKey = focusKey;
  btn.setAttribute("aria-pressed", String(isSelected));
  btn.title = node.tooltip;

  const head = el("span", "flow-node-head");
  const dot = el("span", `step-dot step-dot-${node.tone}`);
  dot.setAttribute("aria-hidden", "true");
  head.appendChild(dot);
  head.appendChild(el("span", "flow-node-title", t(lang, `flow.node.${node.id}`)));
  btn.appendChild(head);

  const statusCls =
    node.tone === "danger"
      ? "flow-node-status flow-node-status-danger"
      : node.tone === "neutral"
        ? "flow-node-status flow-node-status-neutral"
        : "flow-node-status";
  btn.appendChild(el("span", statusCls, node.status));
  if (node.meta) btn.appendChild(el("span", "flow-node-meta", node.meta));
  btn.addEventListener("click", () => onSelect({ kind: "node", id: node.id }, focusKey));
  return btn;
}

export function buildFlowGraphView(options: {
  lang: UiLang;
  phase: string;
  readOnly: boolean;
  activity: ProgressActivitySnapshot;
  selection: FlowSelection;
  hasDecisionAi: boolean;
  onSelect: (next: FlowSelection, focusKey: string) => void;
}): HTMLElement {
  const { lang, phase, readOnly, activity, selection, hasDecisionAi, onSelect } = options;
  const activeEdge = resolveActiveFlowEdge(phase, readOnly, activity);
  const roleById = new Map(activity.roles.map((r) => [r.role_id, r]));
  const edgeById = new Map(activity.flow_edges.map((e) => [e.edge_id, e]));
  const loopEdge = edgeById.get("reviewer_to_writer");
  const hasLoop = Boolean(loopEdge?.active || activeEdge === "reviewer_to_writer");
  const checkedDraftNum = activity.events.some((ev) => ev.kind === "review_round")
    ? activity.latest_draft_number
    : null;

  const roleStatus = (id: "you" | "writer" | "fact_check" | "reviewer", fallback: string): string =>
    localizeKnownText(lang, roleById.get(id)?.status_label || fallback);
  const roleTone = (id: "you" | "writer" | "fact_check" | "reviewer"): ActivityTone =>
    roleById.get(id)?.tone || "neutral";

  const nodes: FlowNodeSpec[] = [
    { id: "you", tooltip: t(lang, "flow.desc.you"), status: roleStatus("you", "Ready to approve"), tone: roleTone("you"), nextEdge: "you_to_writer" },
    { id: "writer", tooltip: t(lang, "flow.desc.writer"), status: roleStatus("writer", "Waiting for plan"), tone: roleTone("writer"), nextEdge: "writer_to_fact_check" },
    {
      id: "fact_check",
      tooltip: hasDecisionAi ? t(lang, "flow.desc.fact_check_ai") : t(lang, "flow.desc.fact_check_no_ai"),
      status: roleStatus("fact_check", "Waiting for draft"),
      tone: roleTone("fact_check"),
      meta: hasDecisionAi ? t(lang, "stepper.decisionModel") : t(lang, "badge.noAi"),
      nextEdge: "fact_check_to_reviewer",
    },
    {
      id: "reviewer",
      tooltip: t(lang, "flow.desc.reviewer"),
      status: roleStatus("reviewer", "Waiting for checks"),
      tone: roleTone("reviewer"),
      meta: fmtReviewerMetaLine(lang, checkedDraftNum),
      nextEdge: "reviewer_to_final",
    },
    {
      id: "final",
      tooltip: localizeKnownText(lang, activity.readiness.headline),
      status: localizeKnownText(lang, activity.readiness.status_label),
      tone: activity.readiness.tone,
      meta: activity.readiness.deliverables[0]?.filename || undefined,
    },
  ];

  const stage = el("section", "flow-stage");
  stage.setAttribute("aria-label", t(lang, "flow.ariaLabel"));
  const track = el("div", hasLoop ? "flow-track flow-track-has-loop" : "flow-track");
  for (const node of nodes) {
    const isSelected = selection.kind === "node" && selection.id === node.id;
    track.appendChild(buildFlowNodeButton(lang, node, isSelected, onSelect));
    if (node.nextEdge) {
      const edgeObj = edgeById.get(node.nextEdge);
      track.appendChild(buildForwardConnector(node.nextEdge, activeEdge === node.nextEdge, Boolean(edgeObj?.active)));
    }
  }
  if (hasLoop) {
    for (const part of buildRevisionLoopElements(lang, loopEdge, activeEdge === "reviewer_to_writer", selection, onSelect)) {
      track.appendChild(part);
    }
  }
  stage.appendChild(track);
  return stage;
}

export function buildTimelineView(options: {
  lang: UiLang;
  activity: ProgressActivitySnapshot;
  selectedEventId: string | null;
  onSelectEvent: (ev: ProgressTimelineEvent, focusKey: string) => void;
}): HTMLElement {
  const { lang, activity, selectedEventId, onSelectEvent } = options;
  if (activity.events.length === 0) {
    return el(
      "div",
      "empty-state",
      activity.empty_reason ? localizeKnownText(lang, activity.empty_reason) : t(lang, "empty.noProgress"),
    );
  }
  const activeId =
    selectedEventId && activity.events.some((e) => e.event_id === selectedEventId)
      ? selectedEventId
      : activity.events[activity.events.length - 1].event_id;

  const list = el("ol", "timeline-list");
  list.setAttribute("role", "list");
  list.setAttribute("aria-label", t(lang, "progress.timelineAria"));

  for (const ev of activity.events) {
    const li = el("li", "timeline-item");
    const isSelected = ev.event_id === activeId;
    const focusKey = `timeline-ev:${ev.event_id}`;
    const btn = el("button", isSelected ? "timeline-item-btn timeline-item-btn-selected" : "timeline-item-btn");
    btn.type = "button";
    btn.dataset.eventId = ev.event_id;
    btn.dataset.focusKey = focusKey;
    btn.setAttribute("aria-pressed", String(isSelected));

    const rail = el("span", "timeline-rail");
    rail.setAttribute("aria-hidden", "true");
    rail.appendChild(el("span", `step-dot step-dot-${ev.tone}`));
    btn.appendChild(rail);

    const body = el("span", "timeline-body");
    const topRow = el("span", "timeline-main");
    const titleText = localizeKnownText(lang, ev.title);
    topRow.appendChild(el("span", "timeline-title", titleText));
    const timeText = formatTimelineClock(ev.timestamp, lang);
    if (timeText) topRow.appendChild(el("span", "timeline-time", timeText));
    body.appendChild(topRow);

    const metaRow = el("span", "timeline-meta");
    const roleNodeKey = ev.kind === "final_ready" ? "final" : ev.sender_role;
    metaRow.appendChild(el("span", "timeline-role-tag", t(lang, `flow.node.${roleNodeKey}`)));
    const statusText = ev.status_label ? localizeKnownText(lang, ev.status_label) : "";
    if (statusText && statusText !== titleText) {
      metaRow.appendChild(el("span", "timeline-status", statusText));
    }
    body.appendChild(metaRow);

    btn.appendChild(body);
    btn.addEventListener("click", () => onSelectEvent(ev, focusKey));
    li.appendChild(btn);
    list.appendChild(li);
  }
  return list;
}
