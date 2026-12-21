// @ts-check
import { constants as fsConstants } from "node:fs";
import { lstat, open } from "node:fs/promises";
import { fileURLToPath } from "node:url";

export const name = "essay-writer-ui";
export const inject = ["connection", "tools"];

export const ALLOWED_APP_TOOLS = Object.freeze(
  new Set([
    "essay_ui_sources_state",
    "essay_ui_writing_sheet",
    "essay_ui_draft_state",
    "essay_ui_draft_edit_sentence",
  ]),
);

export const MAX_UI_HTML_BYTES = 10 * 1024 * 1024 - 1;
export const MAX_TOOL_CALL_BODY_BYTES = 256 * 1024;
export const TOOL_CALL_TIMEOUT_MS = 30_000;

export const UI_CSP_META =
  `<meta http-equiv="Content-Security-Policy" ` +
  `content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; ` +
  `img-src data:; font-src data:; connect-src 'none'; frame-src 'none'; object-src 'none'; ` +
  `base-uri 'none'; form-action 'none'">`;

const MAX_OBJECT_DEPTH = 32;
const READ_CHUNK_BYTES = 64 * 1024;
const HEAD_OPEN_RE = /<head(?:\s[^>]*)?>/i;
const FORBIDDEN_ARG_KEYS = new Set(["__proto__", "constructor", "prototype"]);
const SECRET_SCRUB_RE =
  /(?:sk-[A-Za-z0-9_-]{12,}|AIza[0-9A-Za-z_-]{16,}|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}|xai-[A-Za-z0-9_-]{16,}|(?:OPENALEX|CONSENSUS|GEMINI|TYPESAFE|OPENROUTER)_API_KEY\s*=\s*\S+)/g;
const PATH_SCRUB_RE =
  /(?:[A-Za-z]:[\\/][^\s"'<>|]+|\/(?:Users|Volumes|home|var|tmp|private|etc|opt|usr)\/[^\s"'<>|]+)/g;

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
 * Scrub stack traces, paths, and secret tokens from tool error messages.
 *
 * @param {unknown} raw
 * @returns {string}
 */
export function sanitizeErrorText(raw) {
  if (typeof raw !== "string") {
    return "Tool call failed.";
  }
  const firstLine = raw.split(/\r?\n/)[0] || "";
  const scrubbed = firstLine
    .replace(SECRET_SCRUB_RE, "[redacted]")
    .replace(PATH_SCRUB_RE, "[path]")
    .trim();
  if (!scrubbed) {
    return "Tool call failed.";
  }
  return scrubbed.length > 300 ? scrubbed.slice(0, 297) + "..." : scrubbed;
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

  const timeoutSignal = AbortSignal.timeout(TOOL_CALL_TIMEOUT_MS);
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
  const contentLength = request.headers.get("content-length");
  if (contentLength !== null) {
    const declared = Number(contentLength.trim());
    if (Number.isFinite(declared) && declared > maxBytes) {
      return { ok: false, status: 413, message: "Request body exceeds 256 KiB limit." };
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
            return { ok: false, status: 413, message: "Request body exceeds 256 KiB limit." };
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
      return { ok: false, status: 413, message: "Request body exceeds 256 KiB limit." };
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
 * Create the scoped host route handlers (with disposal-scoped HTML cache).
 *
 * @param {DshHostContext} ctx
 * @param {{ htmlPath?: string }} [options]
 */
export function createHostHandlers(ctx, options = {}) {
  const htmlPath =
    options.htmlPath || fileURLToPath(new URL("../assets/sources.html", import.meta.url));
  /** @type {{ ino: number, mtimeMs: number, size: number, html: string } | null} */
  let htmlCache = null;

  function clearCache() {
    htmlCache = null;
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
    return jsonResponse(callOutcome.body, callOutcome.status);
  }

  return {
    handleUiHtml,
    handleToolCall,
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
}
