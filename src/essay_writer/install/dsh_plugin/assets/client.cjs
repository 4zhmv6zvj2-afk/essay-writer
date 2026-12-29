// @ts-check
"use strict";

/**
 * Factory for the Essay Writer DeepSeek Harness client plugin.
 *
 * @param {(id: string) => any} requireFn
 */
function createEssayWriterClientPlugin(requireFn) {
  const ALLOWED_APP_TOOLS = Object.freeze(
    new Set([
      "essay_ui_sources_state",
      "essay_ui_source_set_title_casing",
      "essay_ui_source_set_manual_citation",
      "essay_ui_writing_sheet",
      "essay_ui_draft_state",
      "essay_ui_draft_edit_sentence",
      "essay_ui_draft_save_section",
      "essay_ui_delete_archived",
    ]),
  );

  /**
   * Stable identity selector required by DSH's `useChat(selector)` store hook.
   *
   * @param {DshChatState} state
   * @returns {DshChatState}
   */
  const IDENTITY_SELECTOR = (state) => state;

  const COMPLETED_TOOL_PHASES = Object.freeze(
    new Set(["end", "done", "result", "completed", "error", "failed"]),
  );

  const FORBIDDEN_ARG_KEYS = new Set(["__proto__", "constructor", "prototype"]);
  const OPTIONAL_REMOTE_SERVICES = ["remote", "remote.session"];
  const REQUIRED_CLIENT_SERVICES = ["sidebarRightTabs", "slots"];
  const MAX_MESSAGE_CHARS = 16_000;
  const MAX_OPEN_FILE_URI_CHARS = 4096;
  const MAX_TOOL_ARGS_JSON_CHARS = 262_144;
  const MAX_OPEN_FILE_CONCURRENT = 2;
  const OPEN_FILE_COOLDOWN_MS = 500;
  const OPEN_FILE_RATE_WINDOW_MS = 10_000;
  const OPEN_FILE_RATE_MAX = 6;
  const MAX_OBJECT_DEPTH = 32;
  const REFRESH_DEBOUNCE_MS = 150;
  const MESSAGE_RATE_WINDOW_MS = 10_000;
  const MESSAGE_RATE_MAX = 10;
  const MESSAGE_DEDUP_MS = 1_000;
  const ESSAY_ID_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
  const RESOLVED_COLOR_RE =
    /^(?:rgba?\(\s*\d+(?:\.\d+)?\s*(?:,\s*\d+(?:\.\d+)?\s*){2}(?:,\s*(?:0|1|0?\.\d+)\s*)?\)|rgba?\(\s*\d+(?:\.\d+)?\s+\d+(?:\.\d+)?\s+\d+(?:\.\d+)?(?:\s*\/\s*(?:0|1|0?\.\d+|\d+(?:\.\d+)?%))?\s*\))$/i;

  // Strict whitelist matching `@modelcontextprotocol/ext-apps` McpUiStyleVariableKey.
  const MCP_UI_STYLE_VARIABLE_KEYS = Object.freeze(
    new Set([
      "--color-background-primary",
      "--color-background-secondary",
      "--color-background-tertiary",
      "--color-background-inverse",
      "--color-background-ghost",
      "--color-background-info",
      "--color-background-danger",
      "--color-background-success",
      "--color-background-warning",
      "--color-background-disabled",
      "--color-text-primary",
      "--color-text-secondary",
      "--color-text-tertiary",
      "--color-text-inverse",
      "--color-text-ghost",
      "--color-text-info",
      "--color-text-danger",
      "--color-text-success",
      "--color-text-warning",
      "--color-text-disabled",
      "--color-border-primary",
      "--color-border-secondary",
      "--color-border-tertiary",
      "--color-border-inverse",
      "--color-border-ghost",
      "--color-border-info",
      "--color-border-danger",
      "--color-border-success",
      "--color-border-warning",
      "--color-border-disabled",
      "--color-ring-primary",
      "--color-ring-secondary",
      "--color-ring-inverse",
      "--color-ring-info",
      "--color-ring-danger",
      "--color-ring-success",
      "--color-ring-warning",
      "--font-sans",
      "--font-mono",
      "--font-weight-normal",
      "--font-weight-medium",
      "--font-weight-semibold",
      "--font-weight-bold",
      "--font-text-xs-size",
      "--font-text-sm-size",
      "--font-text-md-size",
      "--font-text-lg-size",
      "--font-heading-xs-size",
      "--font-heading-sm-size",
      "--font-heading-md-size",
      "--font-heading-lg-size",
      "--font-heading-xl-size",
      "--font-heading-2xl-size",
      "--font-heading-3xl-size",
      "--font-text-xs-line-height",
      "--font-text-sm-line-height",
      "--font-text-md-line-height",
      "--font-text-lg-line-height",
      "--font-heading-xs-line-height",
      "--font-heading-sm-line-height",
      "--font-heading-md-line-height",
      "--font-heading-lg-line-height",
      "--font-heading-xl-line-height",
      "--font-heading-2xl-line-height",
      "--font-heading-3xl-line-height",
      "--border-radius-xs",
      "--border-radius-sm",
      "--border-radius-md",
      "--border-radius-lg",
      "--border-radius-xl",
      "--border-radius-full",
      "--border-width-regular",
      "--shadow-hairline",
      "--shadow-sm",
      "--shadow-md",
      "--shadow-lg",
    ]),
  );

  /** @type {ReadonlyArray<[string, ReadonlyArray<string>]>} */
  const DSH_TOKEN_MAP = Object.freeze([
    ["--color-background-primary", ["--dsw-alias-bg-base", "--dsw-alias-bg-layer-1"]],
    ["--color-background-secondary", ["--dsw-alias-bg-layer-2", "--dsw-alias-bg-subtle"]],
    ["--color-background-tertiary", ["--dsw-alias-bg-layer-3", "--dsw-alias-bg-hover"]],
    ["--color-text-primary", ["--dsw-alias-text-primary", "--dsw-alias-label-primary"]],
    ["--color-text-secondary", ["--dsw-alias-text-secondary", "--dsw-alias-label-secondary"]],
    ["--color-text-tertiary", ["--dsw-alias-text-tertiary", "--dsw-alias-label-tertiary"]],
    ["--color-border-primary", ["--dsw-alias-border-primary", "--dsw-alias-border-l1"]],
    ["--color-border-secondary", ["--dsw-alias-border-secondary", "--dsw-alias-border-l2"]],
    ["--color-ring-primary", ["--dsw-alias-brand-primary", "--dsw-alias-accent-primary"]],
  ]);

  /**
   * @param {unknown} value
   * @returns {value is Record<string, unknown>}
   */
  function isPlainObject(value) {
    if (typeof value !== "object" || value === null || Array.isArray(value)) {
      return false;
    }
    const proto = Object.getPrototypeOf(value);
    return proto === Object.prototype || proto === null;
  }

  /**
   * @param {unknown} id
   * @returns {id is string | number}
   */
  function isValidRequestId(id) {
    return typeof id === "string" || (typeof id === "number" && Number.isFinite(id));
  }

  /**
   * Build a JSON-RPC 2.0 error object, never emitting `id: null`.
   *
   * @param {unknown} id
   * @param {number} code
   * @param {string} message
   * @returns {Record<string, unknown>}
   */
  function buildJsonRpcError(id, code, message) {
    /** @type {Record<string, unknown>} */
    const out = {
      jsonrpc: "2.0",
      error: { code, message },
    };
    if (isValidRequestId(id)) {
      out.id = id;
    }
    return out;
  }

  /**
   * @param {unknown} value
   * @param {number} [depth]
   * @returns {unknown}
   */
  function sanitizeArguments(value, depth = 0) {
    if (depth > MAX_OBJECT_DEPTH) {
      throw new Error("Arguments exceed maximum nesting depth.");
    }
    if (value === null || typeof value !== "object") {
      return value;
    }
    if (Array.isArray(value)) {
      return value.map((item) => sanitizeArguments(item, depth + 1));
    }
    if (!isPlainObject(value)) {
      throw new Error("Arguments must be plain JSON values.");
    }
    /** @type {Record<string, unknown>} */
    const clean = {};
    for (const key of Object.getOwnPropertyNames(value)) {
      if (FORBIDDEN_ARG_KEYS.has(key) || key.toLowerCase() === "db_path") {
        throw new Error("Arguments contain a forbidden key.");
      }
      clean[key] = sanitizeArguments(value[key], depth + 1);
    }
    return clean;
  }

  /**
   * Mint a UUIDv4 request id via `crypto.randomUUID` or `crypto.getRandomValues`.
   *
   * @param {any} [cryptoObj]
   * @returns {string}
   */
  function mintRequestId(cryptoObj) {
    const c = cryptoObj !== undefined ? cryptoObj : typeof crypto !== "undefined" ? crypto : null;
    if (c && typeof c.randomUUID === "function") {
      return c.randomUUID();
    }
    if (c && typeof c.getRandomValues === "function") {
      const bytes = new Uint8Array(16);
      c.getRandomValues(bytes);
      bytes[6] = (bytes[6] & 0x0f) | 0x40;
      bytes[8] = (bytes[8] & 0x3f) | 0x80;
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
      return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
    }
    throw new Error("Secure random generator unavailable.");
  }

  /**
   * @param {DshClientContext | null | undefined} ctx
   * @returns {string}
   */
  function resolveHostVersion(ctx) {
    const candidates = [
      () => ctx?.hostVersion,
      () => ctx?.appVersion,
      () => ctx?.version,
      () => ctx?.connection?.version,
    ];
    for (const cand of candidates) {
      try {
        const value = cand();
        if (typeof value === "string" && value.trim()) {
          return value.trim();
        }
      } catch {
        // Context properties outside the declared Cordis service scope are optional metadata.
      }
    }
    return "0.0.0";
  }

  /**
   * Resolve the optional `remote.session` namespace without tripping Cordis's
   * injection-scoped service proxy on hosts that do not provide it.
   *
   * @param {DshClientContext | null | undefined} ctx
   * @returns {DshRemoteService["session"] | null}
   */
  function resolveRemoteSession(ctx) {
    try {
      const session = ctx?.remote?.session;
      return session && typeof session === "object" ? session : null;
    } catch {
      return null;
    }
  }

  /**
   * @param {any} [doc]
   * @returns {"dark" | "light"}
   */
  function detectHostTheme(doc) {
    const d = doc !== undefined ? doc : typeof document !== "undefined" ? document : null;
    if (!d) {
      return "light";
    }
    /** @param {any} el */
    const hasDarkAttr = (el) => {
      if (!el || typeof el.hasAttribute !== "function") {
        return false;
      }
      if (!el.hasAttribute("data-ds-dark-theme")) {
        return false;
      }
      const val = typeof el.getAttribute === "function" ? el.getAttribute("data-ds-dark-theme") : "";
      return val !== "false" && val !== "0";
    };
    return hasDarkAttr(d.body) || hasDarkAttr(d.documentElement) ? "dark" : "light";
  }

  /**
   * Resolve DSH `--dsw-alias-*` CSS tokens into concrete `rgb(...)`/`rgba(...)`
   * strings via a hidden probe element. Never forwards raw `var(...)` expressions
   * and strictly filters keys to `MCP_UI_STYLE_VARIABLE_KEYS`.
   *
   * @param {any} [doc]
   * @param {any} [win]
   * @returns {Record<string, string>}
   */
  function resolveHostStyleVariables(doc, win) {
    const d = doc !== undefined ? doc : typeof document !== "undefined" ? document : null;
    const w = win !== undefined ? win : typeof window !== "undefined" ? window : null;
    /** @type {Record<string, string>} */
    const resolved = {};
    if (!d || !w || typeof w.getComputedStyle !== "function" || !d.body) {
      return resolved;
    }

    const bodyStyle = w.getComputedStyle(d.body);
    const rootStyle = d.documentElement ? w.getComputedStyle(d.documentElement) : null;
    const probe = d.createElement("div");
    probe.style.position = "fixed";
    probe.style.visibility = "hidden";
    probe.style.pointerEvents = "none";
    probe.style.width = "0";
    probe.style.height = "0";
    probe.style.overflow = "hidden";
    d.body.appendChild(probe);

    try {
      for (const [mcpKey, dshCandidates] of DSH_TOKEN_MAP) {
        if (!MCP_UI_STYLE_VARIABLE_KEYS.has(mcpKey)) {
          continue;
        }
        for (const dshVar of dshCandidates) {
          const definedRaw =
            (bodyStyle && typeof bodyStyle.getPropertyValue === "function"
              ? bodyStyle.getPropertyValue(dshVar).trim()
              : "") ||
            (rootStyle && typeof rootStyle.getPropertyValue === "function"
              ? rootStyle.getPropertyValue(dshVar).trim()
              : "");
          if (!definedRaw) {
            continue;
          }
          probe.style.color = "";
          probe.style.color = `var(${dshVar})`;
          const computed = w.getComputedStyle(probe)?.color;
          if (
            typeof computed === "string" &&
            !computed.includes("var(") &&
            RESOLVED_COLOR_RE.test(computed.trim())
          ) {
            resolved[mcpKey] = computed.trim();
            break;
          }
        }
      }
    } finally {
      if (typeof probe.remove === "function") {
        probe.remove();
      } else if (probe.parentNode && typeof probe.parentNode.removeChild === "function") {
        probe.parentNode.removeChild(probe);
      }
    }
    return resolved;
  }

  /**
   * @param {unknown} raw
   * @returns {string | null}
   */
  function validateEssayId(raw) {
    if (typeof raw !== "string") {
      return null;
    }
    const trimmed = raw.trim();
    return ESSAY_ID_RE.test(trimmed) ? trimmed : null;
  }

  /**
   * Return whether a completed chat tool invocation should trigger a debounced
   * `ui/notifications/tool-result` refresh in the sidebar iframe.
   *
   * @param {unknown} toolName
   * @returns {boolean}
   */
  function shouldTriggerRefreshForToolName(toolName) {
    if (typeof toolName !== "string" || !toolName.trim()) {
      return false;
    }
    const name = toolName.trim();
    if (name.startsWith("mcp__essay_writer__")) {
      const suffix = name.slice("mcp__essay_writer__".length);
      return !suffix.startsWith("essay_ui_");
    }
    if (name === "mcp__essay_reviewer__essay_review") {
      return true;
    }
    const lowered = name.toLowerCase();
    return (
      lowered === "subagent" ||
      lowered === "workflow" ||
      lowered.endsWith("__subagent") ||
      lowered.endsWith("__workflow") ||
      lowered.endsWith("/subagent") ||
      lowered.endsWith("/workflow")
    );
  }

  /**
   * @param {unknown} value
   * @returns {value is Record<string, any>}
   */
  function isRecordObject(value) {
    return typeof value === "object" && value !== null && !Array.isArray(value);
  }

  /**
   * Extract a validated `essay_id` from a tool invocation or result record.
   *
   * @param {unknown} record
   * @param {number} [depth]
   * @returns {string | null}
   */
  function extractValidatedEssayId(record, depth = 0) {
    if (depth > 4 || !isRecordObject(record)) {
      return null;
    }
    const direct = validateEssayId(record.essay_id);
    if (direct) {
      return direct;
    }
    if (isRecordObject(record.structuredContent)) {
      const fromStructured = validateEssayId(record.structuredContent.essay_id);
      if (fromStructured) {
        return fromStructured;
      }
    }
    if (isRecordObject(record.arguments)) {
      const fromArgs = validateEssayId(record.arguments.essay_id);
      if (fromArgs) {
        return fromArgs;
      }
    }
    if (isRecordObject(record.args)) {
      const fromShortArgs = validateEssayId(record.args.essay_id);
      if (fromShortArgs) {
        return fromShortArgs;
      }
    }
    if (isRecordObject(record.input)) {
      const fromInput = validateEssayId(record.input.essay_id);
      if (fromInput) {
        return fromInput;
      }
    }
    const rawArgumentCandidates = [
      record.argsRaw,
      isRecordObject(record.call) ? record.call.argsRaw : undefined,
    ];
    for (const rawArgs of rawArgumentCandidates) {
      if (
        typeof rawArgs !== "string" ||
        rawArgs.length > MAX_TOOL_ARGS_JSON_CHARS ||
        !rawArgs.includes("essay_id")
      ) {
        continue;
      }
      try {
        const parsedArgs = JSON.parse(rawArgs);
        if (isRecordObject(parsedArgs)) {
          const fromRawArgs = validateEssayId(parsedArgs.essay_id);
          if (fromRawArgs) {
            return fromRawArgs;
          }
        }
      } catch {
        // Arguments may still be streaming; absence of a parsed id is expected.
      }
    }
    if (isRecordObject(record.result)) {
      const fromResult = extractValidatedEssayId(record.result, depth + 1);
      if (fromResult) {
        return fromResult;
      }
    }
    if (isRecordObject(record.output)) {
      const fromOutput = extractValidatedEssayId(record.output, depth + 1);
      if (fromOutput) {
        return fromOutput;
      }
    }
    return null;
  }

  /**
   * Extract completed refresh-eligible tool events from a `useChat(selector)` snapshot.
   *
   * @param {DshChatState | null | undefined} chatState
   * @returns {Array<{ key: string, toolName: string, essayId: string | null }>}
   */
  function collectCompletedToolEvents(chatState) {
    /** @type {Array<{ key: string, toolName: string, essayId: string | null }>} */
    const out = [];
    if (!chatState || typeof chatState !== "object") {
      return out;
    }
    /** @type {Map<string, number>} */
    const seenIndexByKey = new Map();

    /**
     * @param {unknown} item
     * @param {string} fallbackKey
     */
    const inspectItem = (item, fallbackKey) => {
      if (!isRecordObject(item)) {
        return;
      }
      const toolName =
        typeof item.toolName === "string"
          ? item.toolName
          : typeof item.name === "string"
            ? item.name
            : typeof item.tool === "string"
              ? item.tool
              : isRecordObject(item.call) && typeof item.call.name === "string"
                ? item.call.name
                : "";
      if (!shouldTriggerRefreshForToolName(toolName)) {
        return;
      }
      const status = typeof item.status === "string" ? item.status.toLowerCase() : "";
      const phase = typeof item.phase === "string" ? item.phase.toLowerCase() : "";
      const isDone =
        status === "completed" ||
        status === "done" ||
        status === "success" ||
        status === "error" ||
        status === "failed" ||
        COMPLETED_TOOL_PHASES.has(phase) ||
        item.kind === "tool-result" ||
        item.completed === true ||
        item.result !== undefined ||
        item.output !== undefined ||
        item.structuredContent !== undefined;
      if (!isDone) {
        return;
      }
      const key =
        typeof item.id === "string" && item.id
          ? item.id
          : typeof item.callId === "string" && item.callId
            ? item.callId
            : typeof item.toolCallId === "string" && item.toolCallId
              ? item.toolCallId
              : fallbackKey;
      const fullKey = `${key}:${toolName}`;
      const essayId = extractValidatedEssayId(item);
      const existingIdx = seenIndexByKey.get(fullKey);
      if (existingIdx !== undefined) {
        if (!out[existingIdx].essayId && essayId) {
          out[existingIdx].essayId = essayId;
        }
        return;
      }
      seenIndexByKey.set(fullKey, out.length);
      out.push({
        key: fullKey,
        toolName,
        essayId,
      });
    };

    /**
     * @param {unknown} node
     * @param {string} fallbackKey
     */
    const inspectNode = (node, fallbackKey) => {
      if (!isRecordObject(node)) {
        return;
      }
      const nodeId = typeof node.id === "string" && node.id ? node.id : fallbackKey;
      if (isRecordObject(node.data) && isRecordObject(node.data.root)) {
        inspectItem(node.data.root, `${nodeId}:root`);
      }
      inspectItem(node, nodeId);
      if (Array.isArray(node.toolCalls)) {
        node.toolCalls.forEach((tc, tIdx) => inspectItem(tc, `${nodeId}:tc:${tIdx}`));
      }
      if (Array.isArray(node.content)) {
        node.content.forEach((part, pIdx) => {
          if (
            isRecordObject(part) &&
            (part.type === "tool_result" ||
              part.type === "tool-result" ||
              part.type === "tool_call" ||
              part.type === "tool-call")
          ) {
            inspectItem(part, `${nodeId}:p:${pIdx}`);
          }
        });
      }
    };

    /** @type {unknown[] | null} */
    let nodeValues = null;
    if (
      chatState.nodes instanceof Map ||
      (isRecordObject(chatState.nodes) && typeof chatState.nodes.values === "function")
    ) {
      try {
        nodeValues = Array.from(chatState.nodes.values());
      } catch {
        nodeValues = null;
      }
    }
    if (nodeValues) {
      nodeValues.forEach((node, idx) => inspectNode(node, `n:${idx}`));
    } else if (Array.isArray(chatState.nodes)) {
      chatState.nodes.forEach((node, idx) => inspectNode(node, `n:${idx}`));
    }
    if (isRecordObject(chatState.legacy) && Array.isArray(chatState.legacy.nodes)) {
      chatState.legacy.nodes.forEach((node, idx) => inspectNode(node, `ln:${idx}`));
    }

    if (Array.isArray(chatState.toolResults)) {
      chatState.toolResults.forEach((item, idx) => inspectItem(item, `tr:${idx}`));
    }
    if (Array.isArray(chatState.toolCalls)) {
      chatState.toolCalls.forEach((item, idx) => inspectItem(item, `tc:${idx}`));
    }
    if (Array.isArray(chatState.messages)) {
      chatState.messages.forEach((msg, mIdx) => {
        if (!isRecordObject(msg)) {
          return;
        }
        if (msg.role === "tool" || msg.type === "tool_result") {
          inspectItem(msg, `m:${mIdx}`);
        }
        if (Array.isArray(msg.content)) {
          msg.content.forEach((part, pIdx) => {
            if (isRecordObject(part) && (part.type === "tool_result" || part.type === "tool-result")) {
              inspectItem(part, `m:${mIdx}:p:${pIdx}`);
            }
          });
        }
        if (Array.isArray(msg.toolCalls)) {
          msg.toolCalls.forEach((tc, tIdx) => inspectItem(tc, `m:${mIdx}:tc:${tIdx}`));
        }
      });
    }
    return out;
  }

  /**
   * Create the SEP-1865 JSON-RPC 2.0 bridge controller between the sandboxed
   * `srcdoc` iframe and the DSH host routes / remote prompt API.
   *
   * @param {{
   *   ctx: DshClientContext,
   *   getIframeWindow: () => { postMessage(data: unknown, targetOrigin: string): void } | null | undefined,
   *   getSessionId: () => string | null | undefined,
   *   getRemoteSession?: () => DshRemoteService["session"] | null | undefined,
   *   getTheme?: () => "dark" | "light",
   *   getStyleVariables?: () => Record<string, string>,
   *   fetchFn?: typeof fetch,
   *   cryptoObj?: any,
   *   nowFn?: () => number,
   *   setTimeoutFn?: typeof setTimeout,
   *   clearTimeoutFn?: typeof clearTimeout,
   *   debounceMs?: number,
   * }} options
   */
  function createRpcBridge(options) {
    const fetchImpl = options.fetchFn || globalThis.fetch;
    const nowFn = options.nowFn || (() => Date.now());
    const setTimer = options.setTimeoutFn || setTimeout;
    const clearTimer = options.clearTimeoutFn || clearTimeout;
    const debounceMs = typeof options.debounceMs === "number" ? options.debounceMs : REFRESH_DEBOUNCE_MS;

    /**
     * @returns {DshRemoteService["session"] | null}
     */
    function getActiveRemoteSession() {
      if (typeof options.getRemoteSession === "function") {
        const injected = options.getRemoteSession();
        return injected && typeof injected === "object" ? injected : null;
      }
      return resolveRemoteSession(options.ctx);
    }

    let initialized = false;
    let disposed = false;
    /** @type {Record<string, unknown>[]} */
    const queuedNotifications = [];

    let messageInFlight = false;
    /** @type {Set<string>} */
    const openFileInFlight = new Set();
    /** @type {Map<string, number>} */
    const lastOpenFileAtByUri = new Map();
    /** @type {number[]} */
    const recentOpenFileTimestamps = [];
    /** @type {number[]} */
    const recentMessageTimestamps = [];
    let lastMessageText = "";
    let lastMessageAt = -Infinity;

    /** @type {ReturnType<typeof setTimeout> | null} */
    let refreshTimer = null;
    /** @type {string | null} */
    let pendingRefreshEssayId = null;

    /**
     * @param {Record<string, unknown>} payload
     */
    function postToIframe(payload) {
      if (disposed) {
        return;
      }
      const win = options.getIframeWindow();
      if (win && typeof win.postMessage === "function") {
        win.postMessage(payload, "*");
      }
    }

    /**
     * @param {Record<string, unknown>} notification
     */
    function sendOrQueueNotification(notification) {
      if (disposed) {
        return;
      }
      if (!initialized) {
        const method = typeof notification.method === "string" ? notification.method : "";
        const existingIdx = method
          ? queuedNotifications.findIndex((item) => item.method === method)
          : -1;
        if (existingIdx >= 0) {
          let merged = notification;
          if (method === "ui/notifications/tool-result") {
            const incomingParams = isRecordObject(notification.params) ? notification.params : null;
            const incomingEssayId =
              incomingParams && isRecordObject(incomingParams.structuredContent)
                ? validateEssayId(incomingParams.structuredContent.essay_id)
                : null;
            const prevParams = isRecordObject(queuedNotifications[existingIdx].params)
              ? queuedNotifications[existingIdx].params
              : null;
            const prevEssayId =
              prevParams && isRecordObject(prevParams.structuredContent)
                ? validateEssayId(prevParams.structuredContent.essay_id)
                : null;
            if (!incomingEssayId && prevEssayId) {
              merged = {
                ...notification,
                params: {
                  ...(incomingParams || { content: [] }),
                  structuredContent: { essay_id: prevEssayId },
                },
              };
            }
          }
          queuedNotifications[existingIdx] = merged;
          return;
        }
        queuedNotifications.push(notification);
        return;
      }
      postToIframe(notification);
    }

    function flushQueuedNotifications() {
      if (!initialized || disposed) {
        return;
      }
      while (queuedNotifications.length > 0) {
        const next = queuedNotifications.shift();
        if (next) {
          postToIframe(next);
        }
      }
    }

    function buildHostContext() {
      const theme = options.getTheme ? options.getTheme() : detectHostTheme();
      const rawVars = options.getStyleVariables
        ? options.getStyleVariables()
        : resolveHostStyleVariables();
      /** @type {Record<string, string>} */
      const variables = {};
      for (const [k, v] of Object.entries(rawVars || {})) {
        if (
          MCP_UI_STYLE_VARIABLE_KEYS.has(k) &&
          typeof v === "string" &&
          v.trim() &&
          !v.includes("var(")
        ) {
          variables[k] = v.trim();
        }
      }
      return {
        theme: theme === "dark" ? "dark" : "light",
        styles: { variables },
      };
    }

    function notifyHostContextChanged() {
      sendOrQueueNotification({
        jsonrpc: "2.0",
        method: "ui/notifications/host-context-changed",
        params: buildHostContext(),
      });
    }

    /**
     * Schedule a debounced `ui/notifications/tool-result` refresh.
     *
     * @param {string | null} [essayId]
     */
    function scheduleToolResultRefresh(essayId) {
      if (disposed) {
        return;
      }
      const validId = validateEssayId(essayId);
      if (validId) {
        pendingRefreshEssayId = validId;
      }
      if (refreshTimer !== null) {
        clearTimer(refreshTimer);
      }
      refreshTimer = setTimer(() => {
        refreshTimer = null;
        const hinted = pendingRefreshEssayId;
        pendingRefreshEssayId = null;
        /** @type {Record<string, unknown>} */
        const params = { content: [] };
        if (hinted) {
          params.structuredContent = { essay_id: hinted };
        }
        sendOrQueueNotification({
          jsonrpc: "2.0",
          method: "ui/notifications/tool-result",
          params,
        });
      }, debounceMs);
    }

    /**
     * @param {string | number} id
     * @param {unknown} params
     */
    async function handleToolsCall(id, params) {
      if (!isPlainObject(params) || typeof params.name !== "string" || !params.name) {
        postToIframe(buildJsonRpcError(id, -32602, "Invalid tools/call parameters."));
        return;
      }
      const toolName = params.name;
      if (!ALLOWED_APP_TOOLS.has(toolName)) {
        postToIframe(buildJsonRpcError(id, -32602, "Tool is not permitted."));
        return;
      }
      const rawArgs = params.arguments === undefined ? {} : params.arguments;
      if (!isPlainObject(rawArgs)) {
        postToIframe(buildJsonRpcError(id, -32602, "Tool arguments must be a JSON object."));
        return;
      }
      /** @type {Record<string, unknown>} */
      let cleanArgs;
      try {
        cleanArgs = /** @type {Record<string, unknown>} */ (sanitizeArguments(rawArgs, 0));
      } catch (err) {
        postToIframe(
          buildJsonRpcError(
            id,
            -32602,
            err instanceof Error ? err.message : "Invalid tool arguments.",
          ),
        );
        return;
      }

      try {
        const res = await fetchImpl("api/essay-writer/tools/call", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ name: toolName, arguments: cleanArgs }),
        });
        /** @type {unknown} */
        let payload = null;
        try {
          payload = await res.json();
        } catch {
          payload = null;
        }
        if (!res.ok) {
          const errObj =
            isPlainObject(payload) && isPlainObject(payload.error) ? payload.error : null;
          const code =
            errObj && typeof errObj.code === "number"
              ? errObj.code
              : res.status === 503 || res.status === 504
                ? -32001
                : -32000;
          const message =
            errObj && typeof errObj.message === "string"
              ? errObj.message
              : "Essay Writer server is unavailable.";
          postToIframe(buildJsonRpcError(id, code, message));
          return;
        }
        if (!isPlainObject(payload)) {
          postToIframe(buildJsonRpcError(id, -32001, "Invalid response from Essay Writer bridge."));
          return;
        }
        const content = Array.isArray(payload.content) ? payload.content : [];
        /** @type {Record<string, unknown>} */
        const result = {
          content,
          isError: Boolean(payload.isError),
        };
        if (isPlainObject(payload.structuredContent)) {
          result.structuredContent = payload.structuredContent;
        }
        postToIframe({ jsonrpc: "2.0", id, result });
      } catch {
        postToIframe(
          buildJsonRpcError(
            id,
            -32001,
            "Essay Writer server is starting or unavailable. Please try again.",
          ),
        );
      }
    }

    /**
     * @param {string | number} id
     * @param {unknown} params
     */
    async function handleUiMessage(id, params) {
      if (!isPlainObject(params)) {
        postToIframe(buildJsonRpcError(id, -32602, "Invalid ui/message parameters."));
        return;
      }
      if (params.role !== "user") {
        postToIframe(buildJsonRpcError(id, -32602, "Only user role messages are permitted."));
        return;
      }
      if (!Array.isArray(params.content) || params.content.length === 0) {
        postToIframe(buildJsonRpcError(id, -32602, "Message content must be a non-empty array."));
        return;
      }
      /** @type {string[]} */
      const parts = [];
      let totalLen = 0;
      for (const block of params.content) {
        if (!isPlainObject(block) || block.type !== "text" || typeof block.text !== "string") {
          postToIframe(buildJsonRpcError(id, -32602, "Only text content blocks are permitted."));
          return;
        }
        totalLen += block.text.length;
        if (totalLen > MAX_MESSAGE_CHARS) {
          postToIframe(
            buildJsonRpcError(id, -32602, `Message exceeds ${MAX_MESSAGE_CHARS} character limit.`),
          );
          return;
        }
        parts.push(block.text);
      }
      const combinedText = parts.join("\n");
      if (!combinedText.trim() || combinedText.length > MAX_MESSAGE_CHARS) {
        postToIframe(buildJsonRpcError(id, -32602, "Message text is empty or exceeds limit."));
        return;
      }

      const remoteSession = getActiveRemoteSession();
      const promptFn = remoteSession?.prompt;
      if (typeof promptFn !== "function") {
        postToIframe(buildJsonRpcError(id, -32601, "Host does not support sending messages."));
        return;
      }

      const rawSessionId = options.getSessionId();
      const sessionId = typeof rawSessionId === "string" ? rawSessionId.trim() : "";
      if (!sessionId) {
        postToIframe(buildJsonRpcError(id, -32000, "No active chat session"));
        return;
      }

      const now = nowFn();
      if (messageInFlight) {
        postToIframe(buildJsonRpcError(id, -32002, "A message is already in flight."));
        return;
      }
      if (combinedText === lastMessageText && now - lastMessageAt < MESSAGE_DEDUP_MS) {
        postToIframe(buildJsonRpcError(id, -32002, "Duplicate message suppressed."));
        return;
      }
      while (
        recentMessageTimestamps.length > 0 &&
        now - recentMessageTimestamps[0] >= MESSAGE_RATE_WINDOW_MS
      ) {
        recentMessageTimestamps.shift();
      }
      if (recentMessageTimestamps.length >= MESSAGE_RATE_MAX) {
        postToIframe(buildJsonRpcError(id, -32002, "Message rate limit exceeded."));
        return;
      }

      let requestId;
      try {
        requestId = mintRequestId(options.cryptoObj);
      } catch {
        postToIframe(buildJsonRpcError(id, -32603, "Failed to mint request identifier."));
        return;
      }

      let clientTimeZone = "UTC";
      try {
        const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
        if (typeof tz === "string" && tz.trim()) {
          clientTimeZone = tz.trim();
        }
      } catch {
        clientTimeZone = "UTC";
      }

      messageInFlight = true;
      recentMessageTimestamps.push(now);
      lastMessageText = combinedText;
      lastMessageAt = now;
      try {
        const outcome = await promptFn.call(remoteSession, {
          requestId,
          sessionId,
          mode: "queue",
          content: [{ type: "text", text: combinedText }],
          clientTimeZone,
        });
        if (isRecordObject(outcome) && outcome.ok === false) {
          postToIframe(buildJsonRpcError(id, -32000, "Failed to send message to chat."));
          return;
        }
        postToIframe({ jsonrpc: "2.0", id, result: {} });
      } catch {
        postToIframe(buildJsonRpcError(id, -32000, "Failed to send message to chat."));
      } finally {
        messageInFlight = false;
      }
    }

    /**
     * Forward desktop PDF/Word open requests (`com.google.antigravity/toggle-aux-pane`)
     * to the authenticated host route `POST api/essay-writer/open-file`.
     *
     * @param {string | number} id
     * @param {unknown} params
     */
    async function handleToggleAuxPane(id, params) {
      if (
        !isPlainObject(params) ||
        params.tabType !== "fileView" ||
        typeof params.uri !== "string" ||
        !params.uri.startsWith("file://") ||
        params.uri.length > MAX_OPEN_FILE_URI_CHARS
      ) {
        postToIframe(buildJsonRpcError(id, -32602, "Invalid params"));
        return;
      }

      const uri = params.uri;
      if (openFileInFlight.has(uri)) {
        postToIframe({ jsonrpc: "2.0", id, result: { isError: false } });
        return;
      }
      if (openFileInFlight.size >= MAX_OPEN_FILE_CONCURRENT) {
        postToIframe({ jsonrpc: "2.0", id, result: { isError: true } });
        return;
      }
      const now = nowFn();
      const prevAt = lastOpenFileAtByUri.get(uri);
      if (prevAt !== undefined && now - prevAt < OPEN_FILE_COOLDOWN_MS) {
        postToIframe({ jsonrpc: "2.0", id, result: { isError: true } });
        return;
      }
      while (
        recentOpenFileTimestamps.length > 0 &&
        now - recentOpenFileTimestamps[0] >= OPEN_FILE_RATE_WINDOW_MS
      ) {
        recentOpenFileTimestamps.shift();
      }
      if (recentOpenFileTimestamps.length >= OPEN_FILE_RATE_MAX) {
        postToIframe({ jsonrpc: "2.0", id, result: { isError: true } });
        return;
      }
      if (lastOpenFileAtByUri.size >= 200) {
        for (const [k, ts] of lastOpenFileAtByUri) {
          if (now - ts >= OPEN_FILE_COOLDOWN_MS) {
            lastOpenFileAtByUri.delete(k);
          }
        }
      }
      openFileInFlight.add(uri);
      lastOpenFileAtByUri.set(uri, now);
      recentOpenFileTimestamps.push(now);
      try {
        const res = await fetchImpl("api/essay-writer/open-file", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ uri }),
        });
        /** @type {unknown} */
        let data = null;
        try {
          data = await res.json();
        } catch {
          data = null;
        }
        const dataRec = isPlainObject(data) ? data : null;
        const errObj = dataRec && isPlainObject(dataRec.error) ? dataRec.error : null;
        if (
          res.status === 501 ||
          dataRec?.supported === false ||
          errObj?.code === -32601
        ) {
          postToIframe(buildJsonRpcError(id, -32601, "Method not found"));
          return;
        }
        if (res.status === 200 && dataRec?.ok === true) {
          postToIframe({ jsonrpc: "2.0", id, result: { isError: false } });
          return;
        }
        postToIframe({ jsonrpc: "2.0", id, result: { isError: true } });
      } catch {
        postToIframe({ jsonrpc: "2.0", id, result: { isError: true } });
      } finally {
        openFileInFlight.delete(uri);
      }
    }

    /**
     * Handle a raw browser `MessageEvent` with strict `event.source` AND
     * `event.origin === "null"` checks before touching `event.data`.
     *
     * @param {{ source?: unknown, origin?: unknown, data?: unknown }} event
     */
    async function handleMessageEvent(event) {
      if (disposed || !event) {
        return;
      }
      const iframeWin = options.getIframeWindow();
      if (!iframeWin || event.source !== iframeWin) {
        return;
      }
      if (event.origin !== "null") {
        return;
      }
      const msg = event.data;
      if (!isPlainObject(msg) || msg.jsonrpc !== "2.0" || typeof msg.method !== "string") {
        return;
      }

      const hasId = Object.prototype.hasOwnProperty.call(msg, "id") && msg.id !== undefined;
      if (!hasId) {
        // JSON-RPC 2.0 notification: NEVER send a response.
        if (msg.method === "ui/notifications/initialized") {
          initialized = true;
          flushQueuedNotifications();
        }
        return;
      }

      if (!isValidRequestId(msg.id)) {
        // Invalid id (e.g. null/object): emit error without `id` (never `id: null`).
        postToIframe(buildJsonRpcError(undefined, -32600, "Invalid Request id."));
        return;
      }

      const id = msg.id;
      const params = msg.params;

      if (msg.method === "ping") {
        postToIframe({ jsonrpc: "2.0", id, result: {} });
        return;
      }

      if (msg.method === "ui/initialize") {
        initialized = false;
        queuedNotifications.length = 0;
        if (refreshTimer !== null) {
          clearTimer(refreshTimer);
          refreshTimer = null;
        }
        pendingRefreshEssayId = null;
        const requestedProto =
          isPlainObject(params) &&
          typeof params.protocolVersion === "string" &&
          params.protocolVersion.trim()
            ? params.protocolVersion.trim()
            : "2026-01-26";
        const hasPromptApi = typeof getActiveRemoteSession()?.prompt === "function";
        /** @type {Record<string, unknown>} */
        const hostCapabilities = {
          serverTools: {},
        };
        if (hasPromptApi) {
          hostCapabilities.message = { text: {} };
        }
        postToIframe({
          jsonrpc: "2.0",
          id,
          result: {
            protocolVersion: requestedProto,
            hostInfo: {
              name: "DeepSeek Harness",
              version: resolveHostVersion(options.ctx),
            },
            hostCapabilities,
            hostContext: buildHostContext(),
          },
        });
        return;
      }

      if (msg.method === "tools/call") {
        await handleToolsCall(id, params);
        return;
      }

      if (msg.method === "ui/message") {
        await handleUiMessage(id, params);
        return;
      }

      if (msg.method === "com.google.antigravity/toggle-aux-pane") {
        await handleToggleAuxPane(id, params);
        return;
      }

      // `ui/update-model-context` and any other unsupported method return
      // JSON-RPC -32601 (Method not found).
      postToIframe(buildJsonRpcError(id, -32601, "Method not found"));
    }

    function dispose() {
      disposed = true;
      if (refreshTimer !== null) {
        clearTimer(refreshTimer);
        refreshTimer = null;
      }
      queuedNotifications.length = 0;
      openFileInFlight.clear();
      lastOpenFileAtByUri.clear();
      recentOpenFileTimestamps.length = 0;
    }

    return {
      handleMessageEvent,
      notifyHostContextChanged,
      scheduleToolResultRefresh,
      dispose,
      isInitialized: () => initialized,
    };
  }

  /**
   * Fetch the CSP-hardened UI HTML document from the authenticated host route.
   *
   * @param {typeof fetch} [fetchFn]
   * @param {AbortSignal} [signal]
   * @returns {Promise<string>}
   */
  async function fetchUiHtml(fetchFn, signal) {
    const f = fetchFn || globalThis.fetch;
    const response = await f("api/essay-writer/ui-html", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
      signal,
    });
    if (!response.ok) {
      throw new Error(`Failed to load Essay Writer UI (${response.status})`);
    }
    return response.text();
  }

  /**
   * @param {DshClientContext} ctx
   */
  function apply(ctx) {
    const React = requireFn("react");

    /** @param {Record<string, unknown>} [props] */
    function QuillIcon(props) {
      const size = props && typeof props.size === "number" ? props.size : 16;
      return React.createElement(
        "svg",
        {
          xmlns: "http://www.w3.org/2000/svg",
          viewBox: "0 0 24 24",
          width: size,
          height: size,
          fill: "none",
          stroke: "currentColor",
          strokeWidth: 1.8,
          strokeLinecap: "round",
          strokeLinejoin: "round",
          "aria-hidden": true,
        },
        React.createElement("path", {
          d: "M20 4C14 4.5 9.5 8 7 14l-2 6 6-2c6-2.5 9.5-7 10-13-.3-.6-.6-.9-1-1z",
        }),
        React.createElement("path", { d: "M7 17l7-7" }),
        React.createElement("path", { d: "M5 20h8" }),
      );
    }

    function TabTitle() {
      return React.createElement(
        "span",
        { style: { display: "inline-flex", alignItems: "center", gap: "6px" } },
        React.createElement(QuillIcon, { size: 14 }),
        "Essay Writer",
      );
    }

    /** @type {any} */
    let PaneErrorBoundary = null;
    if (typeof React.Component === "function") {
      class EssayWriterPaneErrorBoundary extends React.Component {
        /** @param {any} props */
        constructor(props) {
          super(props);
          this.state = { hasError: false, retryKey: 0 };
          this.handleRetry = () => {
            this.setState((/** @type {{ hasError: boolean, retryKey: number }} */ prev) => ({
              hasError: false,
              retryKey: (prev ? prev.retryKey : 0) + 1,
            }));
          };
        }

        static getDerivedStateFromError() {
          return { hasError: true };
        }

        render() {
          if (this.state && this.state.hasError) {
            return React.createElement(
              "div",
              {
                style: {
                  padding: "16px",
                  display: "flex",
                  flexDirection: "column",
                  gap: "10px",
                  fontSize: "13px",
                },
              },
              React.createElement(
                "div",
                null,
                "Essay Writer sidebar encountered an error. Try reloading.",
              ),
              React.createElement(
                "button",
                {
                  type: "button",
                  onClick: this.handleRetry,
                  style: { alignSelf: "flex-start", padding: "6px 12px", cursor: "pointer" },
                },
                "Retry",
              ),
            );
          }
          const retryKey = this.state ? this.state.retryKey : 0;
          if (React.Fragment) {
            return React.createElement(React.Fragment, { key: retryKey }, this.props.children);
          }
          return React.createElement(
            "div",
            {
              key: retryKey,
              style: {
                display: "flex",
                flexDirection: "column",
                flex: "1 1 auto",
                minHeight: 0,
                width: "100%",
                height: "100%",
              },
            },
            this.props.children,
          );
        }
      }
      PaneErrorBoundary = EssayWriterPaneErrorBoundary;
    }

    /**
     * @param {{
     *   ctx: DshClientContext,
     *   getRemoteSession?: () => DshRemoteService["session"] | null | undefined,
     *   slotProps?: DshSlotProps,
     * }} props
     */
    function EssayWriterPane(props) {
      const paneCtx = props.ctx;
      const getRemoteSession = props.getRemoteSession;
      const slotProps = props.slotProps || {};

      /** @type {DshChatState | null | undefined} */
      let chatState = null;
      if (typeof slotProps.useChat === "function") {
        try {
          chatState = slotProps.useChat(IDENTITY_SELECTOR);
        } catch {
          chatState = null;
        }
      }

      /** @type {DshTabInfo | null | undefined} */
      let tabInfo = null;
      if (typeof slotProps.useTabInfo === "function") {
        try {
          tabInfo = slotProps.useTabInfo();
        } catch {
          tabInfo = null;
        }
      }

      const [html, setHtml] = React.useState(/** @type {string | null} */ (null));
      const [errorMsg, setErrorMsg] = React.useState(/** @type {string | null} */ (null));
      const [reloadSeq, setReloadSeq] = React.useState(0);

      const iframeRef = React.useRef(/** @type {HTMLIFrameElement | null} */ (null));
      const sessionIdRef = React.useRef(/** @type {string | null} */ (null));
      const bridgeRef = React.useRef(/** @type {ReturnType<typeof createRpcBridge> | null} */ (null));
      const seenToolKeysRef = React.useRef(/** @type {Set<string>} */ (new Set()));
      const seenToolInitRef = React.useRef(false);
      const prevVisibleRef = React.useRef(Boolean(tabInfo?.tab?.visible));

      const liveSessionId =
        typeof slotProps.sessionId === "string" && slotProps.sessionId.trim()
          ? slotProps.sessionId.trim()
          : chatState && typeof chatState.sessionId === "string" && chatState.sessionId.trim()
            ? chatState.sessionId.trim()
            : chatState &&
                typeof chatState.activeSessionId === "string" &&
                chatState.activeSessionId.trim()
              ? chatState.activeSessionId.trim()
              : null;
      sessionIdRef.current = liveSessionId;

      React.useEffect(() => {
        const controller = new AbortController();
        setErrorMsg(null);
        fetchUiHtml(globalThis.fetch, controller.signal)
          .then((docHtml) => {
            if (!controller.signal.aborted) {
              setHtml(docHtml);
            }
          })
          .catch(() => {
            if (!controller.signal.aborted) {
              setErrorMsg("Could not load the Essay Writer sidebar. Try reloading.");
            }
          });
        return () => {
          controller.abort();
        };
      }, [reloadSeq]);

      React.useEffect(() => {
        const bridge = createRpcBridge({
          ctx: paneCtx,
          getRemoteSession,
          getIframeWindow: () => iframeRef.current?.contentWindow,
          getSessionId: () => sessionIdRef.current,
          getTheme: () => detectHostTheme(document),
          getStyleVariables: () => resolveHostStyleVariables(document, window),
        });
        bridgeRef.current = bridge;

        /** @param {MessageEvent} event */
        const onMessage = (event) => {
          void bridge.handleMessageEvent(event);
        };
        window.addEventListener("message", onMessage);

        /** @type {MutationObserver | null} */
        let observer = null;
        if (typeof MutationObserver === "function") {
          observer = new MutationObserver(() => {
            bridge.notifyHostContextChanged();
          });
          const observerOpts = {
            attributes: true,
            attributeFilter: ["data-ds-dark-theme"],
          };
          if (document.body) {
            observer.observe(document.body, observerOpts);
          }
          if (document.documentElement) {
            observer.observe(document.documentElement, observerOpts);
          }
        }

        return () => {
          window.removeEventListener("message", onMessage);
          if (observer) {
            observer.disconnect();
          }
          bridge.dispose();
          bridgeRef.current = null;
        };
      }, [paneCtx]);

      React.useEffect(() => {
        const events = collectCompletedToolEvents(chatState);
        if (!seenToolInitRef.current) {
          if (chatState) {
            seenToolInitRef.current = true;
            for (const ev of events) {
              seenToolKeysRef.current.add(ev.key);
            }
          }
          return;
        }
        /** @type {string | null} */
        let triggerEssayId = null;
        let hasNew = false;
        for (const ev of events) {
          if (!seenToolKeysRef.current.has(ev.key)) {
            seenToolKeysRef.current.add(ev.key);
            hasNew = true;
            if (ev.essayId) {
              triggerEssayId = ev.essayId;
            }
          }
        }
        if (hasNew && bridgeRef.current) {
          bridgeRef.current.scheduleToolResultRefresh(triggerEssayId);
        }
      }, [chatState]);

      const isVisible = Boolean(tabInfo?.tab?.visible);
      React.useEffect(() => {
        const wasVisible = prevVisibleRef.current;
        prevVisibleRef.current = isVisible;
        if (!wasVisible && isVisible && bridgeRef.current) {
          bridgeRef.current.scheduleToolResultRefresh(null);
        }
      }, [isVisible]);

      if (errorMsg) {
        return React.createElement(
          "div",
          {
            style: {
              padding: "16px",
              display: "flex",
              flexDirection: "column",
              gap: "10px",
              fontSize: "13px",
            },
          },
          React.createElement("div", null, errorMsg),
          React.createElement(
            "button",
            {
              type: "button",
              onClick: () => setReloadSeq((/** @type {number} */ n) => n + 1),
              style: { alignSelf: "flex-start", padding: "6px 12px", cursor: "pointer" },
            },
            "Retry",
          ),
        );
      }

      if (!html) {
        return React.createElement(
          "div",
          { style: { padding: "16px", fontSize: "13px", opacity: 0.75 } },
          "Loading Essay Writer...",
        );
      }

      return React.createElement("iframe", {
        ref: iframeRef,
        title: "Essay Writer",
        sandbox: "allow-scripts",
        srcDoc: html,
        style: {
          width: "100%",
          height: "100%",
          flex: "1 1 auto",
          minHeight: 0,
          border: "0",
          display: "block",
          background: "transparent",
        },
      });
    }

    /** @type {Array<() => void>} */
    const rootDisposers = [];
    /** @param {unknown} maybeDisposer */
    const trackRootDisposer = (maybeDisposer) => {
      if (typeof maybeDisposer === "function") {
        rootDisposers.push(/** @type {() => void} */ (maybeDisposer));
      }
    };

    /** @type {DshRemoteService["session"] | null} */
    let remoteSession = null;

    trackRootDisposer(
      ctx.inject(OPTIONAL_REMOTE_SERVICES, (remoteCtx) => {
        remoteSession = resolveRemoteSession(remoteCtx);
        return () => {
          remoteSession = null;
        };
      }),
    );

    trackRootDisposer(
      ctx.inject(REQUIRED_CLIENT_SERVICES, (injectedCtx) => {
        const sidebarRightTabs = injectedCtx.sidebarRightTabs;
        const slots = injectedCtx.slots;
        if (!sidebarRightTabs || !slots) {
          return;
        }

        /** @type {Array<() => void>} */
        const disposers = [];
        /** @param {unknown} maybeDisposer */
        const trackDisposer = (maybeDisposer) => {
          if (typeof maybeDisposer === "function") {
            disposers.push(/** @type {() => void} */ (maybeDisposer));
          }
        };

        trackDisposer(
          sidebarRightTabs.register({
            id: "essay-writer",
            kind: "essay-writer",
            keepMounted: true,
            title: () => "Essay Writer",
            guide: [
              {
                id: "essay-writer",
                order: 30,
                title: () => "Essay Writer",
                description: () => "Sources, Progress, Writing Sheet, and Draft.",
                icon: QuillIcon,
              },
            ],
          }),
        );

        trackDisposer(
          slots.inject("sidebar.right.pane.tab", () =>
            slots.register({ name: "sidebar.right.pane.tab", key: "essay-writer" }, (slotProps) => {
              const pane = React.createElement(EssayWriterPane, {
                ctx: injectedCtx,
                getRemoteSession: () => remoteSession,
                slotProps,
              });
              return PaneErrorBoundary ? React.createElement(PaneErrorBoundary, null, pane) : pane;
            }),
          ),
        );

        trackDisposer(
          slots.inject("sidebar.right.pane.tab.title", () =>
            slots.register({ name: "sidebar.right.pane.tab.title", key: "essay-writer" }, TabTitle),
          ),
        );

        return () => {
          for (let i = disposers.length - 1; i >= 0; i -= 1) {
            try {
              disposers[i]();
            } catch {
              // Best-effort cleanup during plugin reload/teardown.
            }
          }
          disposers.length = 0;
        };
      }),
    );

    return () => {
      remoteSession = null;
      for (let i = rootDisposers.length - 1; i >= 0; i -= 1) {
        try {
          rootDisposers[i]();
        } catch {
          // Best-effort cleanup during plugin reload/teardown.
        }
      }
      rootDisposers.length = 0;
    };
  }

  return {
    name: "essay-writer-ui-client",
    apply,
    _internals: {
      ALLOWED_APP_TOOLS,
      MCP_UI_STYLE_VARIABLE_KEYS,
      MAX_MESSAGE_CHARS,
      REFRESH_DEBOUNCE_MS,
      buildJsonRpcError,
      mintRequestId,
      resolveHostVersion,
      detectHostTheme,
      resolveHostStyleVariables,
      validateEssayId,
      shouldTriggerRefreshForToolName,
      extractValidatedEssayId,
      collectCompletedToolEvents,
      createRpcBridge,
      fetchUiHtml,
    },
  };
}

if (
  typeof window !== "undefined" &&
  window &&
  typeof window.__ModuleLoader__ === "object" &&
  window.__ModuleLoader__ !== null &&
  typeof window.__ModuleLoader__.load === "function"
) {
  window.__ModuleLoader__.load({
    id: "__DSH_PACKAGE_NAME__",
    factory: createEssayWriterClientPlugin,
  });
} else if (
  typeof module === "object" &&
  module !== null &&
  typeof module.exports === "object"
) {
  module.exports = {
    PACKAGE_NAME: "__DSH_PACKAGE_NAME__",
    createEssayWriterClientPlugin,
  };
}
