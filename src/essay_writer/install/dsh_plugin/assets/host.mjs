// @ts-check
import { constants as fsConstants } from "node:fs";
import { lstat, open, realpath } from "node:fs/promises";
import { resolve as pathResolve } from "node:path";
import { fileURLToPath } from "node:url";

export const name = "essay-writer-ui";
export const inject = ["connection", "tools"];

export const ALLOWED_APP_TOOLS = Object.freeze(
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

export const MAX_UI_HTML_BYTES = 10 * 1024 * 1024 - 1;
export const MAX_TOOL_CALL_BODY_BYTES = 256 * 1024;
export const MAX_OPEN_FILE_BODY_BYTES = 16 * 1024;
export const MAX_OPEN_FILE_URI_LENGTH = 4096;
export const MAX_ALLOWED_FILE_URIS = 2000;
export const MAX_OPEN_FILE_CONCURRENT = 4;
export const OPEN_FILE_RATE_WINDOW_MS = 10_000;
export const OPEN_FILE_RATE_MAX = 10;
export const TOOL_CALL_TIMEOUT_MS = 30_000;
export const INTERACTIVE_TOOL_CALL_TIMEOUT_MS = 165_000;
export const OPEN_FILE_TIMEOUT_MS = 15_000;

export const UI_CSP_META =
  `<meta http-equiv="Content-Security-Policy" ` +
  `content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; ` +
  `img-src data:; font-src data:; connect-src 'none'; frame-src 'none'; object-src 'none'; ` +
  `base-uri 'none'; form-action 'none'">`;

const MAX_OBJECT_DEPTH = 32;
const READ_CHUNK_BYTES = 64 * 1024;
const HEAD_OPEN_RE = /<head(?:\s[^>]*)?>/i;
const FORBIDDEN_ARG_KEYS = new Set(["__proto__", "constructor", "prototype"]);
const ALLOWED_DOCUMENT_EXTENSIONS = Object.freeze(new Set([".pdf", ".docx"]));
const CONTROL_CHAR_RE = /[\x00-\x1f\x7f]/;
const SECRET_SCRUB_RE =
  /(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{16,}|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|xai-[A-Za-z0-9_-]{16,}|(?:OPENALEX|CONSENSUS|GEMINI|TYPESAFE|OPENROUTER)_API_KEY\s*=\s*\S+)/g;
const PATH_SCRUB_RE =
  /(?:file:\/\/[^\s"'<>|]+|\\\\[^\s"'<>|]+|[A-Za-z]:[\\/][^\s"'<>|]+|\/(?:Users|Volumes|home|var|tmp|private|etc|opt|usr|workspace)\/[^\s"'<>|]+)/g;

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
 * @param {unknown} body
 * @param {number} [status]
 * @returns {Response}
 */
function jsonResponse(body, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
    },
  });
}

/**
 * @param {string} html
 * @param {number} [status]
 * @returns {Response}
 */
function htmlResponse(html, status = 200) {
  return new Response(html, {
    status,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "no-store",
      "X-Content-Type-Options": "nosniff",
      "X-Frame-Options": "DENY",
      "Content-Security-Policy": "sandbox; frame-ancestors 'none'; default-src 'none'",
    },
  });
}

/**
 * Inject the zero-egress CSP `<meta>` immediately after the opening `<head>` tag.
 * Fails closed if `<head>` is absent.
 *
 * @param {string} html
 * @returns {string}
 */
export function injectCspMeta(html) {
  if (typeof html !== "string" || !html) {
    throw new Error("UI HTML document is empty.");
  }
  const match = HEAD_OPEN_RE.exec(html);
  if (!match) {
    throw new Error("UI HTML document is missing a <head> tag.");
  }
  const insertAt = match.index + match[0].length;
  return html.slice(0, insertAt) + "\n    " + UI_CSP_META + html.slice(insertAt);
}

/**
 * Read a local HTML asset safely without following symlinks, blocking on FIFOs,
 * or exceeding `MAX_UI_HTML_BYTES`.
 *
 * @param {string} htmlPath
 * @param {{ ino: number, mtimeMs: number, size: number, html: string } | null} [cached]
 * @returns {Promise<{ ino: number, mtimeMs: number, size: number, html: string }>}
 */
export async function readSafeHtmlFile(htmlPath, cached = null) {
  const lst = await lstat(htmlPath);
  if (lst.isSymbolicLink() || !lst.isFile()) {
    throw new Error("UI HTML asset must be a regular non-symlink file.");
  }
  const openFlags =
    fsConstants.O_RDONLY | (fsConstants.O_NOFOLLOW || 0) | (fsConstants.O_NONBLOCK || 0);
  const fh = await open(htmlPath, openFlags);
  try {
    const fst = await fh.stat();
    if (!fst.isFile()) {
      throw new Error("UI HTML asset must be a regular file.");
    }
    if (lst.ino !== 0 && fst.ino !== 0 && (fst.ino !== lst.ino || fst.dev !== lst.dev)) {
      throw new Error("UI HTML asset changed during open.");
    }
    if (fst.size <= 0 || fst.size > MAX_UI_HTML_BYTES) {
      throw new Error("UI HTML asset size is out of bounds.");
    }
    if (
      cached !== null &&
      cached.ino === fst.ino &&
      cached.mtimeMs === fst.mtimeMs &&
      cached.size === fst.size
    ) {
      return cached;
    }
    /** @type {Uint8Array[]} */
    const chunks = [];
    let total = 0;
    const limit = MAX_UI_HTML_BYTES + 1;
    while (total < limit) {
      const toRead = Math.min(READ_CHUNK_BYTES, limit - total);
      const buf = new Uint8Array(toRead);
      const { bytesRead } = await fh.read(buf, 0, toRead, null);
      if (bytesRead <= 0) {
        break;
      }
      chunks.push(buf.subarray(0, bytesRead));
      total += bytesRead;
    }
    if (total <= 0 || total > MAX_UI_HTML_BYTES) {
      throw new Error("UI HTML asset byte count is out of bounds.");
    }
    const merged = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      merged.set(chunk, offset);
      offset += chunk.byteLength;
    }
    const rawHtml = new TextDecoder("utf-8", { fatal: true }).decode(merged);
    const html = injectCspMeta(rawHtml);
    return {
      ino: fst.ino,
      mtimeMs: fst.mtimeMs,
      size: fst.size,
      html,
    };
  } finally {
    await fh.close();
  }
}

/**
 * Recursively reject prototype-pollution keys and `db_path` anywhere in `value`,
 * returning a clean plain copy.
 *
 * @param {unknown} value
 * @param {number} [depth]
 * @returns {unknown}
 */
function sanitizeNestedValue(value, depth = 0) {
  if (depth > MAX_OBJECT_DEPTH) {
    throw new Error("Tool arguments exceed maximum nesting depth.");
  }
  if (value === null || typeof value !== "object") {
    return value;
  }
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeNestedValue(item, depth + 1));
  }
  if (!isPlainObject(value)) {
    throw new Error("Tool arguments must contain only plain JSON values.");
  }
  /** @type {Record<string, unknown>} */
  const clean = {};
  for (const key of Object.getOwnPropertyNames(value)) {
    if (FORBIDDEN_ARG_KEYS.has(key) || key.toLowerCase() === "db_path") {
      throw new Error("Tool arguments contain a forbidden key.");
    }
    clean[key] = sanitizeNestedValue(value[key], depth + 1);
  }
  return clean;
}

/**
 * Validate the parsed JSON body for `POST /api/essay-writer/tools/call`.
 *
 * @param {unknown} payload
 * @returns {{ ok: true, name: string, arguments: Record<string, unknown> } | { ok: false, status: number, message: string }}
 */
export function validateToolCallPayload(payload) {
  if (!isPlainObject(payload)) {
    return { ok: false, status: 400, message: "Request body must be a JSON object." };
  }
  for (const key of Object.getOwnPropertyNames(payload)) {
    if (FORBIDDEN_ARG_KEYS.has(key)) {
      return { ok: false, status: 400, message: "Request body contains a forbidden key." };
    }
  }
  const toolName = payload.name;
  if (typeof toolName !== "string" || !toolName) {
    return { ok: false, status: 400, message: "Tool name must be a non-empty string." };
  }
  if (!ALLOWED_APP_TOOLS.has(toolName)) {
    return { ok: false, status: 403, message: "Tool is not permitted by this UI bridge." };
  }
  const rawArgs = payload.arguments === undefined ? {} : payload.arguments;
  if (!isPlainObject(rawArgs)) {
    return { ok: false, status: 400, message: "Tool arguments must be a JSON object." };
  }
  try {
    const cleanArgs = /** @type {Record<string, unknown>} */ (sanitizeNestedValue(rawArgs, 0));
    return { ok: true, name: toolName, arguments: cleanArgs };
  } catch (err) {
    return {
      ok: false,
      status: 400,
      message: err instanceof Error ? err.message : "Invalid tool arguments.",
    };
  }
}

/**
 * Scrub stack traces, paths, and secret tokens from tool or opener error messages.
 *
 * @param {unknown} raw
 * @param {string} [fallback]
 * @returns {string}
 */
export function sanitizeErrorText(raw, fallback = "Tool call failed.") {
  if (typeof raw !== "string") {
    return fallback;
  }
  const firstLine = raw.split(/\r?\n/)[0] || "";
  const scrubbed = firstLine
    .replace(SECRET_SCRUB_RE, "[redacted]")
    .replace(PATH_SCRUB_RE, "[path]")
    .trim();
  if (!scrubbed) {
    return fallback;
  }
  return scrubbed.length > 300 ? scrubbed.slice(0, 297) + "..." : scrubbed;
}

/**
 * Check whether an arbitrary parsed JSON value contains prototype-pollution keys
 * or exceeds the maximum nesting depth.
 *
 * @param {unknown} value
 * @param {number} [depth]
 * @returns {boolean}
 */
function hasForbiddenKeys(value, depth = 0) {
  if (depth > MAX_OBJECT_DEPTH) {
    return true;
  }
  if (value === null || typeof value !== "object") {
    return false;
  }
  if (Array.isArray(value)) {
    return value.some((item) => hasForbiddenKeys(item, depth + 1));
  }
  if (!isPlainObject(value)) {
    return true;
  }
  for (const key of Object.getOwnPropertyNames(value)) {
    if (FORBIDDEN_ARG_KEYS.has(key)) {
      return true;
    }
    if (hasForbiddenKeys(value[key], depth + 1)) {
      return true;
    }
  }
  return false;
}

/**
 * Validate a local `file://` URI for an allowed essay document (`.pdf` or `.docx`).
 * Rejects non-`file:` schemes, remote/UNC hosts, control characters, query/hash,
 * and unexpected extensions.
 *
 * @param {unknown} rawUri
 * @param {".pdf" | ".docx"} [expectedExt]
 * @returns {{ uri: string, localPath: string, ext: ".pdf" | ".docx" } | null}
 */
export function validateLocalDocumentUri(rawUri, expectedExt) {
  if (typeof rawUri !== "string" || !rawUri || rawUri.length > MAX_OPEN_FILE_URI_LENGTH) {
    return null;
  }
  if (CONTROL_CHAR_RE.test(rawUri)) {
    return null;
  }
  if (expectedExt !== undefined && !ALLOWED_DOCUMENT_EXTENSIONS.has(expectedExt)) {
    return null;
  }
  /** @type {URL} */
  let url;
  try {
    url = new URL(rawUri);
  } catch {
    return null;
  }
  if (url.protocol !== "file:") {
    return null;
  }
  const hostLower = url.hostname.toLowerCase();
  if (hostLower !== "" && hostLower !== "localhost") {
    return null;
  }
  if (url.username || url.password || url.port || url.search || url.hash) {
    return null;
  }
  /** @type {string} */
  let localPath;
  try {
    localPath = fileURLToPath(url);
  } catch {
    return null;
  }
  if (
    !localPath ||
    CONTROL_CHAR_RE.test(localPath) ||
    localPath.startsWith("\\\\") ||
    localPath.startsWith("//")
  ) {
    return null;
  }
  const lowerPath = localPath.toLowerCase();
  /** @type {".pdf" | ".docx" | null} */
  let matchedExt = null;
  if (expectedExt !== undefined) {
    if (lowerPath.endsWith(expectedExt)) {
      matchedExt = expectedExt;
    }
  } else if (lowerPath.endsWith(".pdf")) {
    matchedExt = ".pdf";
  } else if (lowerPath.endsWith(".docx")) {
    matchedExt = ".docx";
  }
  if (!matchedExt) {
    return null;
  }
  const baseName = localPath.split(/[\\/]/).pop() || "";
  if (!baseName || baseName.toLowerCase() === matchedExt) {
    return null;
  }
  return { uri: rawUri, localPath, ext: matchedExt };
}

/**
 * Normalize a local filesystem path for ancestor-symlink equality checks,
 * canonicalizing standard macOS OS-level root symlinks (`/var` -> `/private/var`,
 * `/tmp` -> `/private/tmp`, `/etc` -> `/private/etc`) and case-folding on Windows.
 *
 * @param {string} filePath
 * @returns {string}
 */
function canonicalizeForAncestorCheck(filePath) {
  let normalized = pathResolve(filePath);
  const plat = typeof process === "object" && process ? process.platform : "";
  if (plat === "darwin") {
    if (
      normalized === "/var" ||
      normalized.startsWith("/var/") ||
      normalized === "/tmp" ||
      normalized.startsWith("/tmp/") ||
      normalized === "/etc" ||
      normalized.startsWith("/etc/")
    ) {
      normalized = "/private" + normalized;
    }
  } else if (plat === "win32") {
    normalized = normalized.toLowerCase();
  }
  return normalized;
}

/**
 * Dynamically look up the optional DSH Desktop file-opening service without
 * adding `"desktopFiles"` to Cordis `inject`.
 *
 * @param {DshHostContext} ctx
 * @returns {DshDesktopFilesService | null}
 */
function resolveDesktopFilesService(ctx) {
  /** @type {unknown} */
  let raw;
  if (typeof ctx?.get === "function") {
    try {
      raw = ctx.get("desktopFiles");
    } catch {
      raw = undefined;
    }
  }
  if (raw === undefined) {
    try {
      raw = ctx?.desktopFiles;
    } catch {
      raw = undefined;
    }
  }
  if (typeof raw !== "object" || raw === null) {
    return null;
  }
  const svc = /** @type {DshDesktopFilesService} */ (raw);
  if (typeof svc.open !== "function") {
    return null;
  }
  if (typeof svc.canOpen === "function") {
    try {
      if (svc.canOpen() !== true) {
        return null;
      }
    } catch {
      return null;
    }
  }
  return svc;
}

/**
 * Normalize a raw tool execution result into a SEP-1865 `CallToolResult` shape.
 *
 * @param {string} toolName
 * @param {unknown} rawResult
 * @returns {DshNormalizedToolResult}
 */
export function normalizeToolResult(toolName, rawResult) {
  if (typeof rawResult !== "object" || rawResult === null || Array.isArray(rawResult)) {
    return {
      isError: true,
      content: [{ type: "text", text: "Unexpected response from Essay Writer server." }],
    };
  }
  const rec = /** @type {Record<string, unknown>} */ (rawResult);
  if (
    rec.type === "input_required" ||
    rec.status === "input_required" ||
    rec.kind === "input_required" ||
    Object.prototype.hasOwnProperty.call(rec, "input_required")
  ) {
    return {
      isError: true,
      content: [{ type: "text", text: "Tool requires interactive confirmation in chat." }],
    };
  }

  /** @type {DshTextContent[]} */
  const content = [];
  if (Array.isArray(rec.content)) {
    for (const item of rec.content) {
      if (
        typeof item === "object" &&
        item !== null &&
        /** @type {Record<string, unknown>} */ (item).type === "text" &&
        typeof (/** @type {Record<string, unknown>} */ (item).text) === "string"
      ) {
        content.push({
          type: "text",
          text: /** @type {string} */ (/** @type {Record<string, unknown>} */ (item).text),
        });
      }
    }
  } else if (typeof rec.content === "string") {
    content.push({ type: "text", text: rec.content });
  }

  /** @type {Record<string, unknown> | undefined} */
  let structuredContent;
  if (isPlainObject(rec.structuredContent)) {
    structuredContent = rec.structuredContent;
  } else if (content.length >= 2) {
    try {
      const parsed = JSON.parse(content[1].text);
      if (isPlainObject(parsed) && parsed.tool === toolName && typeof parsed.ok === "boolean") {
        structuredContent = parsed;
      }
    } catch {
      // Non-JSON secondary text block; leave structuredContent unset.
    }
  }

  /** @type {DshNormalizedToolResult} */
  const normalized = {
    content,
    isError: Boolean(rec.isError),
  };
  if (structuredContent !== undefined) {
    normalized.structuredContent = structuredContent;
  }
  return normalized;
}

/**
 * Single host seam for invoking an allowlisted Essay Writer app-only tool.
 *
 * @param {DshHostContext} ctx
 * @param {string} toolName
 * @param {Record<string, unknown>} args
 * @param {AbortSignal | null | undefined} [signal]
 * @returns {Promise<{ status: number, body: unknown }>}
 */
export async function callAppTool(ctx, toolName, args, signal) {
  if (!ALLOWED_APP_TOOLS.has(toolName)) {
    return {
      status: 403,
      body: { error: { code: -32000, message: "Tool is not permitted by this UI bridge." } },
    };
  }
  const fullName = `mcp__essay_writer__${toolName}`;
  const tool = ctx?.tools?.registrations?.get?.(fullName) ?? ctx?.tools?.get?.(fullName);
  const run =
    tool && typeof tool.execute === "function"
      ? tool.execute
      : tool && typeof tool.call === "function"
        ? tool.call
        : null;
  if (!tool || !run) {
    return {
      status: 503,
      body: {
        error: {
          code: -32001,
          message: "Essay Writer server is starting or unavailable. Please try again.",
        },
      },
    };
  }

  const timeoutMs =
    toolName === "essay_ui_delete_archived"
      ? INTERACTIVE_TOOL_CALL_TIMEOUT_MS
      : TOOL_CALL_TIMEOUT_MS;
  const timeoutSignal = AbortSignal.timeout(timeoutMs);
  const combinedSignal =
    signal && typeof AbortSignal.any === "function"
      ? AbortSignal.any([signal, timeoutSignal])
      : signal || timeoutSignal;

  try {
    const rawResult = await run.call(tool, args, { signal: combinedSignal });
    return { status: 200, body: normalizeToolResult(toolName, rawResult) };
  } catch (err) {
    const errRec =
      typeof err === "object" && err !== null ? /** @type {Record<string, unknown>} */ (err) : {};
    if (errRec.code === "MCP_TOOL_ERROR" || errRec.name === "McpToolError") {
      return {
        status: 200,
        body: {
          isError: true,
          content: [{ type: "text", text: sanitizeErrorText(errRec.message) }],
        },
      };
    }
    if (errRec.name === "TimeoutError" || errRec.name === "AbortError") {
      return {
        status: 504,
        body: {
          error: {
            code: -32001,
            message: "Essay Writer tool call timed out. Please try again.",
          },
        },
      };
    }
    return {
      status: 503,
      body: {
        error: {
          code: -32001,
          message: "Essay Writer server is starting or unavailable. Please try again.",
        },
      },
    };
  }
}

/**
 * Read a request body enforcing `maxBytes` strictly BEFORE `JSON.parse`.
 *
 * @param {Request} request
 * @param {number} maxBytes
 * @returns {Promise<{ ok: true, text: string } | { ok: false, status: number, message: string }>}
 */
async function readBoundedUtf8Body(request, maxBytes) {
  const limitMsg = `Request body exceeds ${Math.round(maxBytes / 1024)} KiB limit.`;
  const contentLength = request.headers.get("content-length");
  if (contentLength !== null) {
    const declared = Number(contentLength.trim());
    if (Number.isFinite(declared) && declared > maxBytes) {
      return { ok: false, status: 413, message: limitMsg };
    }
  }

  /** @type {Uint8Array} */
  let bytes;
  if (request.body && typeof request.body.getReader === "function") {
    const reader = request.body.getReader();
    /** @type {Uint8Array[]} */
    const chunks = [];
    let total = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) {
          break;
        }
        if (value) {
          total += value.byteLength;
          if (total > maxBytes) {
            try {
              await reader.cancel();
            } catch {
              // Ignore stream cancel errors after rejection.
            }
            return { ok: false, status: 413, message: limitMsg };
          }
          chunks.push(value);
        }
      }
    } finally {
      reader.releaseLock();
    }
    bytes = new Uint8Array(total);
    let offset = 0;
    for (const chunk of chunks) {
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
  } else {
    const buf = await request.arrayBuffer();
    if (buf.byteLength > maxBytes) {
      return { ok: false, status: 413, message: limitMsg };
    }
    bytes = new Uint8Array(buf);
  }

  try {
    return { ok: true, text: new TextDecoder("utf-8", { fatal: true }).decode(bytes) };
  } catch {
    return { ok: false, status: 400, message: "Request body is not valid UTF-8." };
  }
}

/**
 * Create the scoped host route handlers (with disposal-scoped HTML cache,
 * server-minted document URI allowlist, and file-open rate/concurrency guards).
 *
 * @param {DshHostContext} ctx
 * @param {{ htmlPath?: string, nowFn?: () => number }} [options]
 */
export function createHostHandlers(ctx, options = {}) {
  const htmlPath =
    options.htmlPath || fileURLToPath(new URL("../assets/sources.html", import.meta.url));
  const nowFn = options.nowFn || (() => Date.now());
  /** @type {{ ino: number, mtimeMs: number, size: number, html: string } | null} */
  let htmlCache = null;
  /** @type {Map<string, ".pdf" | ".docx">} */
  const allowedFileUris = new Map();
  let openFileInFlightCount = 0;
  /** @type {number[]} */
  const openFileRateTimestamps = [];

  function clearCache() {
    htmlCache = null;
    allowedFileUris.clear();
    openFileRateTimestamps.length = 0;
    openFileInFlightCount = 0;
  }

  /**
   * @param {unknown} rawUri
   * @param {".pdf" | ".docx"} expectedExt
   */
  function rememberAllowedFileUri(rawUri, expectedExt) {
    const checked = validateLocalDocumentUri(rawUri, expectedExt);
    if (!checked) {
      return;
    }
    if (allowedFileUris.has(checked.uri)) {
      allowedFileUris.delete(checked.uri);
    } else if (allowedFileUris.size >= MAX_ALLOWED_FILE_URIS) {
      const oldest = allowedFileUris.keys().next().value;
      if (oldest !== undefined) {
        allowedFileUris.delete(oldest);
      }
    }
    allowedFileUris.set(checked.uri, checked.ext);
  }

  /**
   * Extract server-minted local document URIs ONLY from the exact schema slots
   * populated by Python `tool_ui_sources.py` (`sources[].pdf_file_uri`,
   * `activity.events[].deliverables[].file_uri`, and
   * `activity.readiness.deliverables[].file_uri`).
   *
   * @param {Record<string, unknown>} structuredContent
   */
  function recordAllowedUrisFromSourcesState(structuredContent) {
    if (structuredContent.ok === false) {
      return;
    }
    /** @type {Record<string, unknown>} */
    let payload = structuredContent;
    if (!Array.isArray(payload.sources) && isPlainObject(payload.data)) {
      payload = payload.data;
    }
    if (Array.isArray(payload.sources)) {
      for (const item of payload.sources) {
        if (isPlainObject(item) && typeof item.pdf_file_uri === "string") {
          rememberAllowedFileUri(item.pdf_file_uri, ".pdf");
        }
      }
    }
    if (isPlainObject(payload.activity)) {
      const activity = payload.activity;
      if (Array.isArray(activity.events)) {
        for (const ev of activity.events) {
          if (isPlainObject(ev) && Array.isArray(ev.deliverables)) {
            for (const deliv of ev.deliverables) {
              if (isPlainObject(deliv) && typeof deliv.file_uri === "string") {
                rememberAllowedFileUri(deliv.file_uri, ".docx");
              }
            }
          }
        }
      }
      if (isPlainObject(activity.readiness) && Array.isArray(activity.readiness.deliverables)) {
        for (const deliv of activity.readiness.deliverables) {
          if (isPlainObject(deliv) && typeof deliv.file_uri === "string") {
            rememberAllowedFileUri(deliv.file_uri, ".docx");
          }
        }
      }
    }
  }

  /**
   * @param {Request} request
   * @returns {Promise<Response>}
   */
  async function handleUiHtml(request) {
    if (request.method && request.method.toUpperCase() !== "POST") {
      return jsonResponse({ error: { code: -32600, message: "Method not allowed." } }, 405);
    }
    const contentType = request.headers.get("content-type") || "";
    const mimeEssence = contentType.split(";", 1)[0].trim().toLowerCase();
    if (mimeEssence !== "application/json") {
      return jsonResponse(
        { error: { code: -32600, message: "Content-Type must be application/json." } },
        415,
      );
    }
    try {
      htmlCache = await readSafeHtmlFile(htmlPath, htmlCache);
      return htmlResponse(htmlCache.html, 200);
    } catch {
      htmlCache = null;
      return jsonResponse(
        { error: { code: -32603, message: "Essay Writer UI asset is unavailable." } },
        500,
      );
    }
  }

  /**
   * @param {Request} request
   * @returns {Promise<Response>}
   */
  async function handleToolCall(request) {
    if (request.method && request.method.toUpperCase() !== "POST") {
      return jsonResponse({ error: { code: -32600, message: "Method not allowed." } }, 405);
    }
    const contentType = request.headers.get("content-type") || "";
    const mimeEssence = contentType.split(";", 1)[0].trim().toLowerCase();
    if (mimeEssence !== "application/json") {
      return jsonResponse(
        { error: { code: -32600, message: "Content-Type must be application/json." } },
        415,
      );
    }
    const bodyResult = await readBoundedUtf8Body(request, MAX_TOOL_CALL_BODY_BYTES);
    if ("status" in bodyResult) {
      return jsonResponse(
        { error: { code: -32600, message: bodyResult.message } },
        bodyResult.status,
      );
    }
    /** @type {unknown} */
    let parsed;
    try {
      parsed = JSON.parse(bodyResult.text);
    } catch {
      return jsonResponse({ error: { code: -32700, message: "Malformed JSON body." } }, 400);
    }
    const validated = validateToolCallPayload(parsed);
    if ("status" in validated) {
      return jsonResponse(
        { error: { code: -32602, message: validated.message } },
        validated.status,
      );
    }
    const callOutcome = await callAppTool(
      ctx,
      validated.name,
      validated.arguments,
      request.signal,
    );
    if (
      callOutcome.status === 200 &&
      (validated.name === "essay_ui_sources_state" ||
        validated.name === "essay_ui_source_set_title_casing" ||
        validated.name === "essay_ui_source_set_manual_citation") &&
      isPlainObject(callOutcome.body) &&
      callOutcome.body.isError !== true &&
      isPlainObject(callOutcome.body.structuredContent)
    ) {
      recordAllowedUrisFromSourcesState(callOutcome.body.structuredContent);
    }
    return jsonResponse(callOutcome.body, callOutcome.status);
  }

  /**
   * @param {Request} request
   * @returns {Promise<Response>}
   */
  async function handleOpenFile(request) {
    if (request.method && request.method.toUpperCase() !== "POST") {
      return jsonResponse({ error: { code: -32600, message: "Method not allowed." } }, 405);
    }
    const contentType = request.headers.get("content-type") || "";
    const mimeEssence = contentType.split(";", 1)[0].trim().toLowerCase();
    if (mimeEssence !== "application/json") {
      return jsonResponse(
        { error: { code: -32600, message: "Content-Type must be application/json." } },
        415,
      );
    }
    const bodyResult = await readBoundedUtf8Body(request, MAX_OPEN_FILE_BODY_BYTES);
    if ("status" in bodyResult) {
      return jsonResponse(
        { error: { code: -32600, message: bodyResult.message } },
        bodyResult.status,
      );
    }
    /** @type {unknown} */
    let parsed;
    try {
      parsed = JSON.parse(bodyResult.text);
    } catch {
      return jsonResponse({ error: { code: -32700, message: "Malformed JSON body." } }, 400);
    }
    if (!isPlainObject(parsed)) {
      return jsonResponse(
        { error: { code: -32602, message: "Request body must be a JSON object." } },
        400,
      );
    }
    if (hasForbiddenKeys(parsed, 0)) {
      return jsonResponse(
        { error: { code: -32602, message: "Request body contains a forbidden key." } },
        400,
      );
    }
    if (typeof parsed.uri !== "string" || !parsed.uri) {
      return jsonResponse(
        { error: { code: -32602, message: "File URI must be a non-empty string." } },
        400,
      );
    }

    const desktopFiles = resolveDesktopFilesService(ctx);
    if (!desktopFiles) {
      return jsonResponse(
        {
          supported: false,
          error: { code: -32601, message: "Desktop file opening is not available in this host." },
        },
        501,
      );
    }

    const now = nowFn();
    while (
      openFileRateTimestamps.length > 0 &&
      now - openFileRateTimestamps[0] >= OPEN_FILE_RATE_WINDOW_MS
    ) {
      openFileRateTimestamps.shift();
    }
    if (
      openFileInFlightCount >= MAX_OPEN_FILE_CONCURRENT ||
      openFileRateTimestamps.length >= OPEN_FILE_RATE_MAX
    ) {
      return jsonResponse(
        {
          ok: false,
          isError: true,
          error: {
            code: -32000,
            message: "Too many file open requests. Please wait a moment.",
          },
        },
        429,
      );
    }

    openFileRateTimestamps.push(now);
    openFileInFlightCount += 1;
    try {
      const expectedExt = allowedFileUris.get(parsed.uri);
      if (!expectedExt) {
        return jsonResponse(
          {
            ok: false,
            isError: true,
            error: { code: -32602, message: "File is not an allowlisted essay document." },
          },
          403,
        );
      }

      const validatedUri = validateLocalDocumentUri(parsed.uri, expectedExt);
      if (!validatedUri) {
        return jsonResponse(
          {
            ok: false,
            isError: true,
            error: { code: -32602, message: "File is not an allowlisted essay document." },
          },
          403,
        );
      }

      /** @type {string} */
      let realTarget;
      try {
        const st = await lstat(validatedUri.localPath);
        if (st.isSymbolicLink() || !st.isFile()) {
          return jsonResponse(
            {
              ok: false,
              isError: true,
              error: { code: -32602, message: "File must be a regular non-symlink document." },
            },
            403,
          );
        }
        realTarget = await realpath(validatedUri.localPath);
        const realBase = realTarget.split(/[\\/]/).pop() || "";
        if (
          !realTarget ||
          CONTROL_CHAR_RE.test(realTarget) ||
          realTarget.startsWith("\\\\") ||
          realTarget.startsWith("//") ||
          !realTarget.toLowerCase().endsWith(expectedExt) ||
          !realBase ||
          realBase.toLowerCase() === expectedExt
        ) {
          return jsonResponse(
            {
              ok: false,
              isError: true,
              error: { code: -32602, message: "Resolved file path is not an allowed document." },
            },
            403,
          );
        }
        const realSt = await lstat(realTarget);
        if (realSt.isSymbolicLink() || !realSt.isFile()) {
          return jsonResponse(
            {
              ok: false,
              isError: true,
              error: {
                code: -32602,
                message: "Resolved file must be a regular non-symlink document.",
              },
            },
            403,
          );
        }
        if (st.ino !== 0 && realSt.ino !== 0 && (realSt.ino !== st.ino || realSt.dev !== st.dev)) {
          return jsonResponse(
            {
              ok: false,
              isError: true,
              error: { code: -32602, message: "File changed during validation." },
            },
            403,
          );
        }
        if (
          canonicalizeForAncestorCheck(realTarget) !==
          canonicalizeForAncestorCheck(validatedUri.localPath)
        ) {
          return jsonResponse(
            {
              ok: false,
              isError: true,
              error: { code: -32602, message: "File path cannot traverse a symbolic link." },
            },
            403,
          );
        }
      } catch {
        return jsonResponse(
          {
            ok: false,
            isError: true,
            error: { code: -32602, message: "File is unavailable or cannot be opened safely." },
          },
          403,
        );
      }

      const timeoutSignal = AbortSignal.timeout(OPEN_FILE_TIMEOUT_MS);
      const signal =
        request.signal && typeof AbortSignal.any === "function"
          ? AbortSignal.any([request.signal, timeoutSignal])
          : request.signal || timeoutSignal;

      try {
        const openResult = await desktopFiles.open({ path: realTarget }, signal);
        if (isPlainObject(openResult) && openResult.opened === false) {
          return jsonResponse(
            {
              ok: false,
              isError: true,
              error: { code: -32000, message: "Could not open file on desktop." },
            },
            200,
          );
        }
        return jsonResponse({ ok: true, opened: true }, 200);
      } catch {
        return jsonResponse(
          {
            ok: false,
            isError: true,
            error: {
              code: -32000,
              message: "Could not open file on desktop.",
            },
          },
          200,
        );
      }
    } finally {
      openFileInFlightCount = Math.max(0, openFileInFlightCount - 1);
    }
  }

  return {
    handleUiHtml,
    handleToolCall,
    handleOpenFile,
    clearCache,
  };
}

/**
 * Cordis plugin entrypoint registering the authenticated host bridge routes.
 *
 * @param {DshHostContext} ctx
 */
export function apply(ctx) {
  const handlers = createHostHandlers(ctx);
  if (typeof ctx.on === "function") {
    ctx.on("dispose", () => {
      handlers.clearCache();
    });
  }
  ctx.connection.fetch.register({
    path: "/api/essay-writer/ui-html",
    methods: ["POST"],
    requestBody: "buffered",
    fetch: handlers.handleUiHtml,
  });
  ctx.connection.fetch.register({
    path: "/api/essay-writer/tools/call",
    methods: ["POST"],
    requestBody: "buffered",
    fetch: handlers.handleToolCall,
  });
  ctx.connection.fetch.register({
    path: "/api/essay-writer/open-file",
    methods: ["POST"],
    requestBody: "buffered",
    fetch: handlers.handleOpenFile,
  });
}
