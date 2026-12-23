import assert from "node:assert/strict";
import { mkdtemp, realpath, rm, symlink, truncate, writeFile, mkdir, utimes } from "node:fs/promises";
import { spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import vm from "node:vm";

import * as hostPlugin from "../src/essay_writer/install/dsh_plugin/assets/host.mjs";

const require = createRequire(import.meta.url);
const clientModule = require("../src/essay_writer/install/dsh_plugin/assets/client.cjs");

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const CLIENT_ASSET_PATH = path.join(
  REPO_ROOT,
  "src/essay_writer/install/dsh_plugin/assets/client.cjs",
);

// ---------------------------------------------------------------------------
// Host bridge (host.mjs) tests
// ---------------------------------------------------------------------------

test("host plugin exports Cordis metadata and registers authenticated POST routes + dispose", () => {
  assert.equal(hostPlugin.name, "essay-writer-ui");
  assert.deepEqual(hostPlugin.inject, ["connection", "tools"]);

  /** @type {any[]} */
  const registered = [];
  /** @type {Record<string, Function>} */
  const hooks = {};
  const ctx = {
    connection: {
      fetch: {
        register(cfg) {
          registered.push(cfg);
        },
      },
    },
    tools: { registrations: new Map() },
    on(event, fn) {
      hooks[event] = fn;
    },
  };

  hostPlugin.apply(ctx);
  assert.equal(registered.length, 3);
  assert.equal(registered[0].path, "/api/essay-writer/ui-html");
  assert.deepEqual(registered[0].methods, ["POST"]);
  assert.equal(registered[0].requestBody, "buffered");
  assert.equal(typeof registered[0].fetch, "function");

  assert.equal(registered[1].path, "/api/essay-writer/tools/call");
  assert.deepEqual(registered[1].methods, ["POST"]);
  assert.equal(registered[1].requestBody, "buffered");
  assert.equal(typeof registered[1].fetch, "function");

  assert.equal(registered[2].path, "/api/essay-writer/open-file");
  assert.deepEqual(registered[2].methods, ["POST"]);
  assert.equal(registered[2].requestBody, "buffered");
  assert.equal(typeof registered[2].fetch, "function");
  assert.equal(typeof hooks.dispose, "function");
  hooks.dispose();
});

test("POST /api/essay-writer/ui-html injects zero-egress CSP, caches by stat, and invalidates on update", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-ui-html-"));
  try {
    const htmlPath = path.join(dir, "sources.html");
    await writeFile(
      htmlPath,
      '<!doctype html><html><HEAD lang="en"><title>V1</title></HEAD><body><header>H</header></body></html>',
      "utf8",
    );

    const handlers = hostPlugin.createHostHandlers(
      { connection: { fetch: { register() {} } }, tools: { registrations: new Map() } },
      { htmlPath },
    );

    const res1 = await handlers.handleUiHtml(
      new Request("http://local/api/essay-writer/ui-html", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }),
    );
    assert.equal(res1.status, 200);
    assert.equal(res1.headers.get("cache-control"), "no-store");
    assert.equal(res1.headers.get("x-content-type-options"), "nosniff");
    assert.equal(res1.headers.get("x-frame-options"), "DENY");
    assert.equal(
      res1.headers.get("content-security-policy"),
      "sandbox; frame-ancestors 'none'; default-src 'none'",
    );
    assert.match(res1.headers.get("content-type") || "", /^text\/html/i);
    const body1 = await res1.text();
    assert.ok(body1.includes(hostPlugin.UI_CSP_META));
    assert.ok(body1.indexOf(hostPlugin.UI_CSP_META) > body1.indexOf('<HEAD lang="en">'));
    assert.ok(body1.indexOf(hostPlugin.UI_CSP_META) < body1.indexOf("<title>V1</title>"));

    // Non-JSON Content-Type rejected with 415 and Cache-Control: no-store (CSRF defense).
    for (const ct of ["", "text/plain", "application/json-evil"]) {
      const res415 = await handlers.handleUiHtml(
        new Request("http://local/api/essay-writer/ui-html", {
          method: "POST",
          headers: ct ? { "Content-Type": ct } : {},
          body: "{}",
        }),
      );
      assert.equal(res415.status, 415, `expected 415 for ${ct}`);
      assert.equal(res415.headers.get("cache-control"), "no-store");
    }

    // Update file on disk (simulating `essay-writer --update`) -> cache invalidates immediately.
    await writeFile(
      htmlPath,
      "<!doctype html><html><head><title>V2-updated</title></head><body>ok</body></html>",
      "utf8",
    );
    const future = new Date(Date.now() + 5000);
    await utimes(htmlPath, future, future);

    const res2 = await handlers.handleUiHtml(
      new Request("http://local/api/essay-writer/ui-html", {
        method: "POST",
        headers: { "Content-Type": "application/json; charset=utf-8" },
        body: "{}",
      }),
    );
    assert.equal(res2.status, 200);
    const body2 = await res2.text();
    assert.ok(body2.includes("<title>V2-updated</title>"));
    assert.ok(body2.includes(hostPlugin.UI_CSP_META));

    // Post-dispose cache clearing: clearCache forces fresh read from disk even if mtime/size stayed equal.
    handlers.clearCache();
    await writeFile(
      htmlPath,
      "<!doctype html><html><head><title>V3-cleared</title></head><body>ok</body></html>",
      "utf8",
    );
    await utimes(htmlPath, future, future);
    const res3 = await handlers.handleUiHtml(
      new Request("http://local/api/essay-writer/ui-html", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      }),
    );
    assert.equal(res3.status, 200);
    assert.ok((await res3.text()).includes("<title>V3-cleared</title>"));

    // Non-POST method refused with 405 and Cache-Control: no-store.
    const resGet = await handlers.handleUiHtml(
      new Request("http://local/api/essay-writer/ui-html", { method: "GET" }),
    );
    assert.equal(resGet.status, 405);
    assert.equal(resGet.headers.get("cache-control"), "no-store");
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("POST /api/essay-writer/ui-html fails closed on missing <head>, symlinks, directories, empty files, and FIFOs", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-ui-sec-"));
  try {
    const dummyCtx = {
      connection: { fetch: { register() {} } },
      tools: { registrations: new Map() },
    };

    const jsonPost = () =>
      new Request("http://local/api/essay-writer/ui-html", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });

    // 1. Missing <head> (only <header> must NOT match <head>!).
    const noHead = path.join(dir, "no-head.html");
    await writeFile(noHead, "<html><body><header>not head</header></body></html>", "utf8");
    const hNoHead = hostPlugin.createHostHandlers(dummyCtx, { htmlPath: noHead });
    const rNoHead = await hNoHead.handleUiHtml(jsonPost());
    assert.equal(rNoHead.status, 500);
    assert.equal(rNoHead.headers.get("cache-control"), "no-store");
    const noHeadText = await rNoHead.text();
    assert.ok(!noHeadText.includes(dir), "must not leak filesystem paths");

    // 2. Symlink refused.
    const realFile = path.join(dir, "real.html");
    await writeFile(realFile, "<html><head></head><body>ok</body></html>", "utf8");
    const linkFile = path.join(dir, "link.html");
    await symlink(realFile, linkFile);
    const hSym = hostPlugin.createHostHandlers(dummyCtx, { htmlPath: linkFile });
    const rSym = await hSym.handleUiHtml(jsonPost());
    assert.equal(rSym.status, 500);

    // 3. Directory refused.
    const subDir = path.join(dir, "subdir.html");
    await mkdir(subDir);
    const hDir = hostPlugin.createHostHandlers(dummyCtx, { htmlPath: subDir });
    const rDir = await hDir.handleUiHtml(jsonPost());
    assert.equal(rDir.status, 500);

    // 4. Empty file refused.
    const emptyFile = path.join(dir, "empty.html");
    await writeFile(emptyFile, "", "utf8");
    const hEmpty = hostPlugin.createHostHandlers(dummyCtx, { htmlPath: emptyFile });
    const rEmpty = await hEmpty.handleUiHtml(jsonPost());
    assert.equal(rEmpty.status, 500);

    // 5. Oversized file (> MAX_UI_HTML_BYTES) refused.
    const oversizedFile = path.join(dir, "oversized.html");
    await writeFile(oversizedFile, "<!doctype html><html><head></head><body></body></html>", "utf8");
    await truncate(oversizedFile, hostPlugin.MAX_UI_HTML_BYTES + 1);
    const hOversized = hostPlugin.createHostHandlers(dummyCtx, { htmlPath: oversizedFile });
    const rOversized = await hOversized.handleUiHtml(jsonPost());
    assert.equal(rOversized.status, 500);

    // 6. POSIX FIFO refused without hanging.
    if (process.platform !== "win32") {
      const fifoPath = path.join(dir, "pipe.html");
      const mk = spawnSync("mkfifo", [fifoPath]);
      if (mk.status === 0) {
        const hFifo = hostPlugin.createHostHandlers(dummyCtx, { htmlPath: fifoPath });
        const rFifo = await hFifo.handleUiHtml(jsonPost());
        assert.equal(rFifo.status, 500);
      }
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("POST /api/essay-writer/tools/call enforces Content-Type, 256 KiB cap, allowlist, and forbidden keys", async () => {
  let called = 0;
  const ctx = {
    connection: { fetch: { register() {} } },
    tools: {
      registrations: new Map([
        [
          "mcp__essay_writer__essay_ui_sources_state",
          {
            async execute(args) {
              called += 1;
              return { content: [{ type: "text", text: "ok" }], structuredContent: { ok: true, args } };
            },
          },
        ],
      ]),
    },
  };
  const { handleToolCall } = hostPlugin.createHostHandlers(ctx);

  // Wrong Content-Type -> 415.
  for (const ct of ["text/plain", "application/json-evil", ""]) {
    const req = new Request("http://local/api/essay-writer/tools/call", {
      method: "POST",
      headers: ct ? { "Content-Type": ct } : {},
      body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
    });
    const res = await handleToolCall(req);
    assert.equal(res.status, 415, `expected 415 for ${ct}`);
    assert.equal(res.headers.get("cache-control"), "no-store");
  }

  // Oversized body (> 256 KiB) -> 413 BEFORE JSON.parse.
  const hugePayload = JSON.stringify({
    name: "essay_ui_sources_state",
    arguments: { pad: "x".repeat(hostPlugin.MAX_TOOL_CALL_BODY_BYTES + 64) },
  });
  const resHuge = await handleToolCall(
    new Request("http://local/api/essay-writer/tools/call", {
      method: "POST",
      headers: { "Content-Type": "application/json; charset=utf-8" },
      body: hugePayload,
    }),
  );
  assert.equal(resHuge.status, 413);
  assert.equal(resHuge.headers.get("cache-control"), "no-store");

  // Non-allowlisted tool -> 403.
  for (const forbiddenTool of ["essay_project", "essay_system", "essay_review", "shell"]) {
    const res403 = await handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: forbiddenTool, arguments: {} }),
      }),
    );
    assert.equal(res403.status, 403, `expected 403 for ${forbiddenTool}`);
  }

  // Forbidden keys (__proto__, constructor, prototype, top-level & nested db_path) -> 400.
  const badBodies = [
    '{"name":"essay_ui_sources_state","arguments":{"__proto__":{"polluted":true}}}',
    '{"name":"essay_ui_sources_state","arguments":{"nested":{"constructor":"x"}}}',
    '{"name":"essay_ui_sources_state","arguments":{"arr":[{"prototype":{}}]}}',
    '{"name":"essay_ui_sources_state","arguments":{"db_path":"/tmp/evil.db"}}',
    '{"name":"essay_ui_sources_state","arguments":{"deep":{"list":[{"DB_PATH":"x"}]}}}',
    '{"name":"essay_ui_sources_state","arguments":[1,2,3]}',
  ];
  for (const rawBody of badBodies) {
    const res400 = await handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: rawBody,
      }),
    );
    assert.equal(res400.status, 400, `expected 400 for ${rawBody}`);
  }
  assert.equal(called, 0);

  // Valid allowlisted tool succeeds with 200 and Cache-Control: no-store.
  const resOk = await handleToolCall(
    new Request("http://local/api/essay-writer/tools/call", {
      method: "POST",
      headers: { "Content-Type": "APPLICATION/JSON; charset=utf-8" },
      body: JSON.stringify({ name: "essay_ui_sources_state", arguments: { essay_id: "MOD1001" } }),
    }),
  );
  assert.equal(resOk.status, 200);
  assert.equal(resOk.headers.get("cache-control"), "no-store");
  const jsonOk = await resOk.json();
  assert.equal(jsonOk.isError, false);
  assert.deepEqual(jsonOk.structuredContent, { ok: true, args: { essay_id: "MOD1001" } });
  assert.equal(called, 1);
});

test("callAppTool handles registrations/get fallback, execute/call binding, McpToolError, missing 503, structuredContent fallback, and input_required", async () => {
  // 1. Missing tool -> 503 with -32001.
  const missingRes = await hostPlugin.callAppTool(
    { connection: { fetch: { register() {} } }, tools: { registrations: new Map() } },
    "essay_ui_draft_state",
    {},
  );
  assert.equal(missingRes.status, 503);
  assert.equal(missingRes.body.error.code, -32001);

  // 2. Fallback ctx.tools.get + tool.call binding + structuredContent fallback from content[1].text.
  const fallbackCtx = {
    connection: { fetch: { register() {} } },
    tools: {
      get(fullName) {
        if (fullName !== "mcp__essay_writer__essay_ui_writing_sheet") {
          return undefined;
        }
        return {
          tag: "bound-ok",
          async call(args, opts) {
            assert.equal(this.tag, "bound-ok");
            assert.ok(opts && opts.signal instanceof AbortSignal);
            return {
              content: [
                { type: "text", text: "Summary" },
                {
                  type: "text",
                  text: JSON.stringify({
                    tool: "essay_ui_writing_sheet",
                    ok: true,
                    data: { essay_id: args.essay_id },
                  }),
                },
                { type: "image", data: "ignored-non-text" },
              ],
            };
          },
        };
      },
    },
  };
  const fallbackRes = await hostPlugin.callAppTool(fallbackCtx, "essay_ui_writing_sheet", {
    essay_id: "MOD1001",
  });
  assert.equal(fallbackRes.status, 200);
  assert.equal(fallbackRes.body.isError, false);
  assert.equal(fallbackRes.body.content.length, 2);
  assert.deepEqual(fallbackRes.body.structuredContent, {
    tool: "essay_ui_writing_sheet",
    ok: true,
    data: { essay_id: "MOD1001" },
  });

  // 3. Mismatched content[1].text tool name MUST NOT be promoted to structuredContent.
  const wrongToolRes = hostPlugin.normalizeToolResult("essay_ui_draft_state", {
    content: [
      { type: "text", text: "Summary" },
      { type: "text", text: JSON.stringify({ tool: "other_tool", ok: true }) },
    ],
  });
  assert.equal(wrongToolRes.structuredContent, undefined);

  // 4. Gate 0 McpToolError -> HTTP 200 { isError: true, content: [{ type: "text", text }] } scrubbed!
  const fakeToken = ["sk", "1234567890", "abcdef1234"].join("-");
  const mcpErrCtx = {
    connection: { fetch: { register() {} } },
    tools: {
      registrations: new Map([
        [
          "mcp__essay_writer__essay_ui_draft_edit_sentence",
          {
            async execute() {
              const err = new Error(
                `Edit failed at /Users/student/secret.db, /Volumes/Data/draft.db, /workspace/student/essay.db, and C:/Users/student/app.db with OPENALEX_API_KEY=${fakeToken}\n    at stackFrame`,
              );
              err.name = "McpToolError";
              err.code = "MCP_TOOL_ERROR";
              throw err;
            },
          },
        ],
      ]),
    },
  };
  const errRes = await hostPlugin.callAppTool(mcpErrCtx, "essay_ui_draft_edit_sentence", {});
  assert.equal(errRes.status, 200);
  assert.equal(errRes.body.isError, true);
  assert.equal(errRes.body.content.length, 1);
  assert.ok(!errRes.body.content[0].text.includes(fakeToken));
  assert.ok(!errRes.body.content[0].text.includes("/Users/student/secret.db"));
  assert.ok(!errRes.body.content[0].text.includes("/Volumes/Data/draft.db"));
  assert.ok(!errRes.body.content[0].text.includes("/workspace/student/essay.db"));
  assert.ok(!errRes.body.content[0].text.includes("C:/Users/student/app.db"));
  assert.ok(!errRes.body.content[0].text.includes("stackFrame"));

  // 5. Non-CallToolResult / input_required shapes rejected defensively.
  assert.equal(hostPlugin.normalizeToolResult("essay_ui_draft_state", null).isError, true);
  assert.equal(
    hostPlugin.normalizeToolResult("essay_ui_draft_state", { type: "input_required" }).isError,
    true,
  );
  assert.equal(
    hostPlugin.normalizeToolResult("essay_ui_draft_state", { status: "input_required" }).isError,
    true,
  );

  // 6. essay_ui_delete_archived and essay_ui_draft_save_section are allowlisted.
  assert.equal(hostPlugin.ALLOWED_APP_TOOLS.has("essay_ui_delete_archived"), true);
  assert.equal(hostPlugin.ALLOWED_APP_TOOLS.has("essay_ui_draft_save_section"), true);
  assert.equal(
    hostPlugin.validateToolCallPayload({
      name: "essay_ui_draft_save_section",
      arguments: {
        essay_id: "URB7010-1",
        section_id: "sec-1",
        expected_ir_sha256: "a".repeat(64),
        markdown: "Valid prose.",
      },
    }).ok,
    true,
  );
  assert.equal(hostPlugin.TOOL_CALL_TIMEOUT_MS, 30_000);
  assert.equal(hostPlugin.INTERACTIVE_TOOL_CALL_TIMEOUT_MS, 165_000);
  const clientSrc = await (await import("node:fs/promises")).readFile(CLIENT_ASSET_PATH, "utf8");
  assert.equal(clientSrc.includes('"essay_ui_delete_archived"'), true);
  assert.equal(clientSrc.includes('"essay_ui_draft_save_section"'), true);
});

// ---------------------------------------------------------------------------
// Client bridge (client.cjs) tests
// ---------------------------------------------------------------------------

test("client.cjs loads via window.__ModuleLoader__, registers right-sidebar tab/slots, and renders sandboxed srcdoc iframe", async () => {
  const { readFile } = await import("node:fs/promises");
  const source = (await readFile(CLIENT_ASSET_PATH, "utf8")).replaceAll(
    "__DSH_PACKAGE_NAME__",
    "@local/essay-writer-mcp",
  );

  /** @type {any} */
  let loadedSpec = null;
  const sandbox = {
    window: {
      __ModuleLoader__: {
        load(spec) {
          loadedSpec = spec;
        },
      },
    },
    globalThis: {},
    console,
    setTimeout,
    clearTimeout,
    AbortController,
    Intl,
    crypto: globalThis.crypto,
  };
  vm.runInNewContext(source, sandbox);
  assert.ok(loadedSpec);
  assert.equal(loadedSpec.id, "@local/essay-writer-mcp");
  assert.equal(typeof loadedSpec.factory, "function");

  // Minimal React stub to verify registration and iframe props without DOM deps.
  const stateValues = ["<html><head></head><body>ok</body></html>", null, 0];
  let stateCursor = 0;
  const fakeReact = {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children };
    },
    useState() {
      const val = stateValues[stateCursor++];
      return [val, () => {}];
    },
    useRef(init) {
      return { current: init };
    },
    useEffect() {},
  };

  const plugin = loadedSpec.factory((id) => {
    assert.equal(id, "react");
    return fakeReact;
  });
  assert.equal(typeof plugin.apply, "function");

  /** @type {string[][]} */
  const injectedServiceSets = [];
  /** @type {any[]} */
  const tabsRegistered = [];
  /** @type {any[]} */
  const slotsRegistered = [];
  const clientCtx = {
    inject(services, cb) {
      const list = Array.from(services);
      injectedServiceSets.push(list);
      if (list.includes("remote")) {
        return cb({ remote: {} });
      }
      return cb({
        sidebarRightTabs: {
          register(cfg) {
            tabsRegistered.push(cfg);
          },
        },
        slots: {
          inject(slotName, factory) {
            const res = factory();
            slotsRegistered.push({ slotName, res });
          },
          register(cfg, renderFn) {
            return { cfg, renderFn };
          },
        },
      });
    },
  };

  plugin.apply(clientCtx);
  assert.deepEqual(injectedServiceSets, [
    ["remote", "remote.session"],
    ["sidebarRightTabs", "slots"],
  ]);
  assert.equal(tabsRegistered.length, 1);
  assert.equal(tabsRegistered[0].id, "essay-writer");
  assert.equal(tabsRegistered[0].kind, "essay-writer");
  assert.equal(tabsRegistered[0].keepMounted, true);
  assert.equal(tabsRegistered[0].title(), "Essay Writer");
  assert.equal(tabsRegistered[0].guide[0].order, 30);

  assert.equal(slotsRegistered.length, 2);
  assert.equal(slotsRegistered[0].slotName, "sidebar.right.pane.tab");
  assert.equal(slotsRegistered[1].slotName, "sidebar.right.pane.tab.title");

  // Render the pane element and verify strict sandbox="allow-scripts" + srcDoc (never src / allow-same-origin).
  const paneRender = slotsRegistered[0].res.renderFn;
  const paneEl = paneRender({ useChat: () => ({ sessionId: "s1" }), useTabInfo: () => ({ tab: { visible: true } }) });
  const rendered = paneEl.type(paneEl.props);
  assert.equal(rendered.type, "iframe");
  assert.equal(rendered.props.sandbox, "allow-scripts");
  assert.equal(rendered.props.src, undefined);
  assert.equal(rendered.props.srcDoc, "<html><head></head><body>ok</body></html>");
});

test("EssayWriterPane keeps one bridge listener across the loading-to-iframe html transition and answers ui/initialize through Cordis-gated remote injection", async () => {
  /** @type {Array<Record<string, any>>} */
  const hooks = [];
  let cursor = 0;
  /** @type {Array<{ index: number, fn: () => void | (() => void), deps?: unknown[] }>} */
  let pendingEffects = [];

  const fakeReact = {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children };
    },
    useState(initial) {
      const index = cursor++;
      if (!hooks[index]) {
        hooks[index] = { value: initial };
      }
      const setValue = (next) => {
        hooks[index].value = typeof next === "function" ? next(hooks[index].value) : next;
      };
      return [hooks[index].value, setValue];
    },
    useRef(initial) {
      const index = cursor++;
      if (!hooks[index]) {
        hooks[index] = { current: initial };
      }
      return hooks[index];
    },
    useEffect(fn, deps) {
      const index = cursor++;
      if (!hooks[index]) {
        hooks[index] = {};
      }
      pendingEffects.push({ index, fn, deps });
    },
  };

  const plugin = clientModule.createEssayWriterClientPlugin((id) => {
    assert.equal(id, "react");
    return fakeReact;
  });

  /** @type {Array<{ data: any, targetOrigin?: string }>} */
  const posted = [];
  const iframeWin = {
    postMessage(data, targetOrigin) {
      posted.push({ data, targetOrigin });
    },
  };
  /** @type {Array<(event: any) => void>} */
  const msgListeners = [];
  let removals = 0;

  const prevWindow = globalThis.window;
  const prevDocument = globalThis.document;
  const prevFetch = globalThis.fetch;
  const prevMutationObserver = globalThis.MutationObserver;
  globalThis.window = /** @type {any} */ ({
    addEventListener(type, fn) {
      if (type === "message") {
        msgListeners.push(fn);
      }
    },
    removeEventListener(type, fn) {
      if (type === "message") {
        const index = msgListeners.indexOf(fn);
        if (index >= 0) {
          msgListeners.splice(index, 1);
          removals += 1;
        }
      }
    },
    getComputedStyle() {
      return { getPropertyValue: () => "", color: "" };
    },
  });
  const makeElement = (attrs) => ({
    hasAttribute: (key) => Object.prototype.hasOwnProperty.call(attrs, key),
    getAttribute: (key) => attrs[key],
    appendChild() {},
  });
  globalThis.document = /** @type {any} */ ({
    body: makeElement({ "data-ds-dark-theme": "" }),
    documentElement: makeElement({}),
    createElement() {
      return { style: {}, remove() {} };
    },
  });
  globalThis.fetch = /** @type {any} */ (async () => ({
    ok: true,
    async text() {
      return "<!doctype html><html><head></head><body>Essay Writer UI loaded</body></html>";
    },
  }));
  globalThis.MutationObserver = undefined;

  const remoteService = {
    session: {
      async prompt() {
        return { ok: true, value: { accepted: true } };
      },
    },
  };
  let paneRender = null;
  /** @type {string[][]} */
  const requestedServiceSets = [];
  const services = {
    remote: remoteService,
    sidebarRightTabs: {
      register() {
        return () => {};
      },
    },
    slots: {
      inject(_name, factory) {
        return factory();
      },
      register(cfg, renderFn) {
        if (cfg.name === "sidebar.right.pane.tab") {
          paneRender = renderFn;
        }
        return () => {};
      },
    },
  };
  const rootCtx = {
    /**
     * @param {string[]} deps
     * @param {(ctx: any) => unknown} callback
     */
    inject(deps, callback) {
      const depList = Array.from(deps);
      requestedServiceSets.push(depList);
      const allowed = new Set(depList);
      const provided = {
        ...services,
        remote: new Proxy(remoteService, {
          get(target, prop, receiver) {
            if (prop === "session" && !allowed.has("remote.session")) {
              throw new Error('cannot get property "remote.session" without inject');
            }
            return Reflect.get(target, prop, receiver);
          },
        }),
      };
      const childTarget = {
        inject: rootCtx.inject,
        get(name) {
          return provided[name];
        },
      };
      // Mirror Cordis: an undeclared service property throws instead of returning undefined.
      const gated = new Proxy(childTarget, {
        get(target, prop, receiver) {
          if (typeof prop !== "string") {
            return Reflect.get(target, prop, receiver);
          }
          if (prop in target) {
            return Reflect.get(target, prop, receiver);
          }
          if (!allowed.has(prop)) {
            throw new Error(`cannot get property "${prop}" without inject`);
          }
          return provided[prop];
        },
      });
      return callback(gated);
    },
  };

  const chatState = { sessionId: "sess-live", nodes: new Map() };
  const slotProps = {
    sessionId: "sess-live",
    useChat(selector) {
      return selector(chatState);
    },
    useTabInfo() {
      return { tab: { visible: true } };
    },
  };

  const depsEqual = (left, right) =>
    Array.isArray(left) &&
    Array.isArray(right) &&
    left.length === right.length &&
    left.every((value, index) => Object.is(value, right[index]));

  const renderPane = () => {
    cursor = 0;
    pendingEffects = [];
    const wrapped = paneRender(slotProps);
    return wrapped.type(wrapped.props);
  };

  /**
   * @param {(() => void) | null} [betweenCleanupAndSetup]
   */
  const flushEffects = (betweenCleanupAndSetup = null) => {
    const changed = pendingEffects.filter((effect) => {
      const previous = hooks[effect.index]?.effect;
      return !previous || !depsEqual(previous.deps, effect.deps);
    });
    for (const effect of changed) {
      const cleanup = hooks[effect.index]?.effect?.cleanup;
      if (hooks[effect.index]?.effect) {
        hooks[effect.index].effect.cleanup = null;
      }
      if (typeof cleanup === "function") {
        cleanup();
      }
    }
    if (betweenCleanupAndSetup) {
      betweenCleanupAndSetup();
    }
    for (const effect of pendingEffects) {
      const previous = hooks[effect.index]?.effect;
      if (previous && depsEqual(previous.deps, effect.deps)) {
        continue;
      }
      const cleanup = effect.fn();
      hooks[effect.index].effect = {
        deps: effect.deps,
        cleanup: typeof cleanup === "function" ? cleanup : null,
      };
    }
  };

  let applyDisposer = null;
  try {
    applyDisposer = plugin.apply(rootCtx);
    assert.equal(typeof paneRender, "function");
    assert.deepEqual(requestedServiceSets, [
      ["remote", "remote.session"],
      ["sidebarRightTabs", "slots"],
    ]);

    const loadingTree = renderPane();
    assert.notEqual(loadingTree.type, "iframe");
    flushEffects();
    assert.equal(msgListeners.length, 1);
    const firstListener = msgListeners[0];

    for (let i = 0; i < 50 && hooks[0].value === null; i += 1) {
      await new Promise((resolve) => setTimeout(resolve, 0));
    }
    assert.match(String(hooks[0].value), /Essay Writer UI loaded/);

    const iframeTree = renderPane();
    assert.equal(iframeTree.type, "iframe");
    assert.equal(iframeTree.props.sandbox, "allow-scripts");
    hooks[3].current = { contentWindow: iframeWin };

    // Simulate the browser delivering the iframe's initial postMessage during the
    // html-transition cleanup/setup window. The pre-existing listener must still answer.
    flushEffects(() => {
      for (const listener of msgListeners.slice()) {
        listener({
          source: iframeWin,
          origin: "null",
          data: {
            jsonrpc: "2.0",
            id: "init-from-iframe",
            method: "ui/initialize",
            params: { protocolVersion: "2026-01-26" },
          },
        });
      }
    });
    await new Promise((resolve) => setTimeout(resolve, 0));

    assert.equal(removals, 0, "html transition must not remove the bridge message listener");
    assert.strictEqual(
      msgListeners[0],
      firstListener,
      "the bridge listener must stay stable when html arrives",
    );
    const initReply = posted.find((entry) => entry.data && entry.data.id === "init-from-iframe");
    assert.ok(initReply, "ui/initialize must be answered without an unhandled rejection");
    assert.equal(initReply.data.result.hostCapabilities.message?.text !== undefined, true);
    assert.equal(initReply.data.result.hostContext.theme, "dark");
  } finally {
    for (const hook of hooks) {
      if (hook.effect && typeof hook.effect.cleanup === "function") {
        hook.effect.cleanup();
      }
    }
    if (typeof applyDisposer === "function") {
      applyDisposer();
    }
    if (prevWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = prevWindow;
    }
    if (prevDocument === undefined) {
      delete globalThis.document;
    } else {
      globalThis.document = prevDocument;
    }
    if (prevFetch === undefined) {
      delete globalThis.fetch;
    } else {
      globalThis.fetch = prevFetch;
    }
    if (prevMutationObserver === undefined) {
      delete globalThis.MutationObserver;
    } else {
      globalThis.MutationObserver = prevMutationObserver;
    }
  }
});

test("client bridge enforces postMessage source+origin, SEP-1865 handshake, notifications, and -32601/-32600", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge } = plugin._internals;

  /** @type {any[]} */
  const posted = [];
  const iframeWin = {
    postMessage(data, targetOrigin) {
      posted.push({ data, targetOrigin });
    },
  };

  // Note: sessionId is initially null, yet ctx.remote.session.prompt IS a function!
  // hostCapabilities.message MUST check prompt API availability, NOT momentary sessionId.
  const bridge = createRpcBridge({
    ctx: {
      hostVersion: "0.3.0-rc.4",
      remote: { session: { async prompt() {} } },
      inject() {},
    },
    getIframeWindow: () => iframeWin,
    getSessionId: () => null,
    getTheme: () => "dark",
    getStyleVariables: () => ({
      "--color-background-primary": "rgb(20, 20, 24)",
      "--dsw-not-whitelisted": "rgb(1, 2, 3)",
      "--color-text-primary": "var(--dsw-raw-must-not-pass)",
    }),
  });

  // 1. Spoofed source or non-null origin ignored completely.
  await bridge.handleMessageEvent({
    source: {},
    origin: "null",
    data: { jsonrpc: "2.0", id: 1, method: "ping" },
  });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "https://evil.example.com",
    data: { jsonrpc: "2.0", id: 2, method: "ping" },
  });
  assert.equal(posted.length, 0);

  // 2. ping -> empty result.
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", id: "p-1", method: "ping" },
  });
  assert.equal(posted.length, 1);
  assert.deepEqual(posted[0].data, { jsonrpc: "2.0", id: "p-1", result: {} });
  assert.equal(posted[0].targetOrigin, "*");

  // 3. ui/initialize -> protocolVersion, hostInfo, hostCapabilities (message present, updateModelContext omitted), filtered hostContext.
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 10,
      method: "ui/initialize",
      params: { protocolVersion: "2026-01-26" },
    },
  });
  const initResp = posted[1].data;
  assert.equal(initResp.id, 10);
  assert.equal(initResp.result.protocolVersion, "2026-01-26");
  assert.deepEqual(initResp.result.hostInfo, { name: "DeepSeek Harness", version: "0.3.0-rc.4" });
  assert.deepEqual(initResp.result.hostCapabilities, {
    serverTools: {},
    message: { text: {} },
  });
  assert.equal("updateModelContext" in initResp.result.hostCapabilities, false);
  assert.deepEqual(initResp.result.hostContext, {
    theme: "dark",
    styles: { variables: { "--color-background-primary": "rgb(20, 20, 24)" } },
  });

  // 3b. ui/initialize with omitted protocolVersion defaults to "2026-01-26".
  const beforeDefaultProto = posted.length;
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 11,
      method: "ui/initialize",
      params: {},
    },
  });
  assert.equal(posted[beforeDefaultProto].data.result.protocolVersion, "2026-01-26");

  // 4. Queued theme notification before ui/notifications/initialized is NOT sent yet, then flushed on initialized.
  const beforeQueued = posted.length;
  bridge.notifyHostContextChanged();
  assert.equal(posted.length, beforeQueued);

  // Notifications NEVER produce a JSON-RPC response.
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", method: "ui/notifications/size-changed", params: { height: 400 } },
  });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", method: "notifications/cancelled", params: { requestId: 9 } },
  });
  assert.equal(posted.length, beforeQueued);

  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", method: "ui/notifications/initialized" },
  });
  assert.equal(posted.length, beforeQueued + 1);
  assert.equal(posted[beforeQueued].data.method, "ui/notifications/host-context-changed");
  assert.equal("id" in posted[beforeQueued].data, false);

  // 5. Unsupported methods return -32601.
  for (const method of ["ui/update-model-context", "unknown/method"]) {
    const before = posted.length;
    await bridge.handleMessageEvent({
      source: iframeWin,
      origin: "null",
      data: { jsonrpc: "2.0", id: `u-${method}`, method, params: {} },
    });
    assert.equal(posted.length, before + 1);
    assert.equal(posted[before].data.id, `u-${method}`);
    assert.equal(posted[before].data.error.code, -32601);
  }

  // 6. Invalid id (null) MUST NEVER emit `id: null`.
  const beforeNullId = posted.length;
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", id: null, method: "unknown/method" },
  });
  assert.equal(posted.length, beforeNullId + 1);
  assert.equal(Object.prototype.hasOwnProperty.call(posted[beforeNullId].data, "id"), false);
  assert.equal(posted[beforeNullId].data.error.code, -32600);

  bridge.dispose();
});

test("client bridge tools/call enforces client-side allowlist, preserves concurrent id types, and maps 503 to -32001", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge } = plugin._internals;

  /** @type {any[]} */
  const posted = [];
  const iframeWin = {
    postMessage(data) {
      posted.push(data);
    },
  };

  /** @type {any[]} */
  const fetchCalls = [];
  /** @type {Record<string, (v: any) => void>} */
  const resolvers = {};

  const fakeFetch = (url, init) => {
    fetchCalls.push({ url, init });
    const body = JSON.parse(init.body);
    if (body.name === "essay_ui_draft_state") {
      return Promise.resolve(
        new Response(JSON.stringify({ error: { code: -32001, message: "Server starting" } }), {
          status: 503,
          headers: { "Content-Type": "application/json" },
        }),
      );
    }
    return new Promise((resolve) => {
      resolvers[body.arguments.tag] = resolve;
    });
  };

  const bridge = createRpcBridge({
    ctx: { inject() {} },
    getIframeWindow: () => iframeWin,
    getSessionId: () => "s1",
    fetchFn: fakeFetch,
  });

  // Disallowed tool blocked client-side without calling fetch.
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", id: 1, method: "tools/call", params: { name: "essay_project", arguments: {} } },
  });
  assert.equal(fetchCalls.length, 0);
  assert.equal(posted[0].error.code, -32602);

  // Concurrent requests with distinct id types (number 42 vs string "req-43") completing out of order.
  const p1 = bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 42,
      method: "tools/call",
      params: { name: "essay_ui_sources_state", arguments: { tag: "first" } },
    },
  });
  const p2 = bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "req-43",
      method: "tools/call",
      params: { name: "essay_ui_writing_sheet", arguments: { tag: "second" } },
    },
  });

  // Resolve second before first!
  resolvers.second(
    new Response(
      JSON.stringify({ content: [{ type: "text", text: "two" }], structuredContent: { ok: true }, isError: false }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );
  resolvers.first(
    new Response(
      JSON.stringify({ content: [{ type: "text", text: "one" }], structuredContent: { ok: true }, isError: false }),
      { status: 200, headers: { "Content-Type": "application/json" } },
    ),
  );
  await Promise.all([p1, p2]);

  assert.equal(fetchCalls[0].url, "api/essay-writer/tools/call");
  const r43 = posted.find((m) => m.id === "req-43");
  const r42 = posted.find((m) => m.id === 42);
  assert.equal(typeof r43.id, "string");
  assert.equal(typeof r42.id, "number");
  assert.equal(r43.result.content[0].text, "two");
  assert.equal(r42.result.content[0].text, "one");

  // 503 response maps to JSON-RPC -32001.
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 99,
      method: "tools/call",
      params: { name: "essay_ui_draft_state", arguments: {} },
    },
  });
  const r99 = posted.find((m) => m.id === 99);
  assert.equal(r99.error.code, -32001);

  bridge.dispose();
});

test("client bridge ui/message reads dynamic sessionId, validates role/blocks/length, mints UUIDv4, and guards in-flight/dedup", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge, mintRequestId } = plugin._internals;

  // Verify getRandomValues UUIDv4 fallback format when randomUUID is absent.
  const fallbackUuid = mintRequestId({
    getRandomValues(arr) {
      for (let i = 0; i < arr.length; i += 1) {
        arr[i] = (i * 17 + 3) & 0xff;
      }
      return arr;
    },
  });
  assert.match(
    fallbackUuid,
    /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/,
  );

  /** @type {any[]} */
  const posted = [];
  const iframeWin = { postMessage(data) { posted.push(data); } };
  /** @type {any[]} */
  const prompts = [];
  let currentSessionId = null;
  let now = 1000;
  /** @type {(() => void) | null} */
  let releasePrompt = null;

  const bridge = createRpcBridge({
    ctx: {
      remote: {
        session: {
          prompt(payload) {
            prompts.push(payload);
            if (payload.content[0].text === "hold-me") {
              return new Promise((resolve) => {
                releasePrompt = resolve;
              });
            }
            return Promise.resolve();
          },
        },
      },
      inject() {},
    },
    getIframeWindow: () => iframeWin,
    getSessionId: () => currentSessionId,
    nowFn: () => now,
  });

  // 1. No active session -> -32000 "No active chat session".
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 1,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "Hello" }] },
    },
  });
  assert.equal(posted[0].error.code, -32000);
  assert.equal(posted[0].error.message, "No active chat session");

  // 2. Dynamically switch to session "sess-live" -> succeeds!
  currentSessionId = "sess-live";
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 2,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "Please revise sentence 2." }] },
    },
  });
  assert.deepEqual(posted[1], { jsonrpc: "2.0", id: 2, result: {} });
  assert.equal(prompts.length, 1);
  assert.equal(prompts[0].sessionId, "sess-live");
  assert.equal(prompts[0].mode, "queue");
  assert.deepEqual(prompts[0].content, [{ type: "text", text: "Please revise sentence 2." }]);
  assert.match(prompts[0].requestId, /^[0-9a-f-]{36}$/i);
  assert.equal(typeof prompts[0].clientTimeZone, "string");
  assert.ok(prompts[0].clientTimeZone.length > 0);

  // 3. Reject non-user role, non-text block, and >16,000 chars.
  for (const [id, params] of [
    [3, { role: "assistant", content: [{ type: "text", text: "hi" }] }],
    [4, { role: "user", content: [{ type: "image", data: "abc" }] }],
    [5, { role: "user", content: [{ type: "text", text: "a".repeat(16_001) }] }],
  ]) {
    const before = posted.length;
    await bridge.handleMessageEvent({
      source: iframeWin,
      origin: "null",
      data: { jsonrpc: "2.0", id, method: "ui/message", params },
    });
    assert.equal(posted[before].error.code, -32602);
  }

  // 4. Duplicate within cooldown suppressed; in-flight concurrent call rejected.
  const beforeDup = posted.length;
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 6,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "Please revise sentence 2." }] },
    },
  });
  assert.equal(posted[beforeDup].error.code, -32002);

  now += 2000;
  const inflight = bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 7,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "hold-me" }] },
    },
  });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 8,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "concurrent-second" }] },
    },
  });
  const r8 = posted.find((m) => m.id === 8);
  assert.equal(r8.error.code, -32002);
  releasePrompt();
  await inflight;
  const r7 = posted.find((m) => m.id === 7);
  assert.deepEqual(r7, { jsonrpc: "2.0", id: 7, result: {} });

  bridge.dispose();
});

test("client bridge checks DSH RemoteResult ok=false from session.prompt before reporting ui/message success", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge } = plugin._internals;

  /** @type {any[]} */
  const posted = [];
  const iframeWin = { postMessage(data) { posted.push(data); } };
  /** @type {unknown} */
  let nextPromptResult = { ok: true, value: { accepted: true } };
  const bridge = createRpcBridge({
    ctx: {
      remote: {
        session: {
          async prompt() {
            return nextPromptResult;
          },
        },
      },
      inject() {},
    },
    getIframeWindow: () => iframeWin,
    getSessionId: () => "sess-live",
    nowFn: (() => {
      let now = 1_000;
      return () => (now += 10_000);
    })(),
  });

  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 1,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "accepted" }] },
    },
  });
  assert.deepEqual(posted[0], { jsonrpc: "2.0", id: 1, result: {} });

  nextPromptResult = { ok: false, error: { code: "session/not-found", message: "No such session" } };
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: 2,
      method: "ui/message",
      params: { role: "user", content: [{ type: "text", text: "refused" }] },
    },
  });
  assert.equal(posted[1].id, 2);
  assert.equal(posted[1].error.code, -32000);
  assert.equal(posted[1].error.message, "Failed to send message to chat.");
  assert.equal("result" in posted[1], false);

  bridge.dispose();
});

test("client bridge theme detection, probe variable resolution, and debounced tool-result refresh", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const {
    detectHostTheme,
    resolveHostStyleVariables,
    shouldTriggerRefreshForToolName,
    validateEssayId,
    createRpcBridge,
  } = plugin._internals;

  // Theme detection on body vs documentElement.
  const makeEl = (attrs) => ({
    hasAttribute: (k) => Object.prototype.hasOwnProperty.call(attrs, k),
    getAttribute: (k) => attrs[k],
  });
  assert.equal(detectHostTheme({ body: makeEl({ "data-ds-dark-theme": "" }), documentElement: makeEl({}) }), "dark");
  assert.equal(detectHostTheme({ body: makeEl({}), documentElement: makeEl({ "data-ds-dark-theme": "true" }) }), "dark");
  assert.equal(detectHostTheme({ body: makeEl({ "data-ds-dark-theme": "false" }), documentElement: makeEl({}) }), "light");
  assert.equal(detectHostTheme({ body: makeEl({}), documentElement: makeEl({}) }), "light");

  // Hidden probe resolves DSH --dsw-alias-* tokens to rgb(...) and omits unresolved/raw var(...).
  let probeRemoved = false;
  const probe = {
    style: {},
    remove() {
      probeRemoved = true;
    },
  };
  const fakeDoc = {
    body: {
      appendChild() {},
    },
    documentElement: {},
    createElement(tag) {
      assert.equal(tag, "div");
      return probe;
    },
  };
  const dshDefs = {
    "--dsw-alias-bg-base": "#181a1f",
    "--dsw-alias-text-primary": "var(--broken-raw)",
  };
  const fakeWin = {
    getComputedStyle(target) {
      if (target === fakeDoc.body) {
        return { getPropertyValue: (k) => dshDefs[k] || "" };
      }
      if (target === fakeDoc.documentElement) {
        return { getPropertyValue: () => "" };
      }
      if (target === probe) {
        if (probe.style.color === "var(--dsw-alias-bg-base)") {
          return { color: "rgb(24, 26, 31)" };
        }
        return { color: "var(--broken-raw)" };
      }
      return { color: "" };
    },
  };
  const vars = resolveHostStyleVariables(fakeDoc, fakeWin);
  assert.deepEqual(vars, { "--color-background-primary": "rgb(24, 26, 31)" });
  assert.equal(probeRemoved, true);

  // Tool refresh filter & essay_id validation.
  assert.equal(shouldTriggerRefreshForToolName("mcp__essay_writer__essay_draft"), true);
  assert.equal(shouldTriggerRefreshForToolName("mcp__essay_reviewer__essay_review"), true);
  assert.equal(shouldTriggerRefreshForToolName("subagent"), true);
  assert.equal(shouldTriggerRefreshForToolName("workflow"), true);
  assert.equal(shouldTriggerRefreshForToolName("mcp__essay_writer__essay_ui_sources_state"), false);
  assert.equal(shouldTriggerRefreshForToolName("mcp__essay_writer__essay_ui_draft_state"), false);
  assert.equal(shouldTriggerRefreshForToolName("other_tool"), false);

  assert.equal(validateEssayId("MOD1004AA-1"), "MOD1004AA-1");
  assert.equal(validateEssayId("../escape"), null);
  assert.equal(validateEssayId("bad id"), null);
  assert.equal(validateEssayId("A".repeat(65)), null);

  // Debounced refresh coalesces rapid triggers into one ui/notifications/tool-result.
  /** @type {any[]} */
  const posted = [];
  const iframeWin = { postMessage(data) { posted.push(data); } };
  /** @type {Array<() => void>} */
  const scheduled = [];
  let timerId = 0;
  const cancelled = new Set();

  const bridge = createRpcBridge({
    ctx: { inject() {} },
    getIframeWindow: () => iframeWin,
    getSessionId: () => "s1",
    debounceMs: 150,
    setTimeoutFn(fn, ms) {
      assert.equal(ms, 150);
      const id = ++timerId;
      scheduled.push(() => {
        if (!cancelled.has(id)) {
          fn();
        }
      });
      return /** @type {any} */ (id);
    },
    clearTimeoutFn(id) {
      cancelled.add(id);
    },
  });

  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", method: "ui/notifications/initialized" },
  });

  bridge.scheduleToolResultRefresh("../evil");
  bridge.scheduleToolResultRefresh("MOD1004AA-2");
  for (const run of scheduled) {
    run();
  }
  assert.equal(posted.length, 1);
  assert.deepEqual(posted[0], {
    jsonrpc: "2.0",
    method: "ui/notifications/tool-result",
    params: {
      content: [],
      structuredContent: { essay_id: "MOD1004AA-2" },
    },
  });

  bridge.dispose();
});

// ---------------------------------------------------------------------------
// Desktop file opening (POST /api/essay-writer/open-file & toggle-aux-pane)
// ---------------------------------------------------------------------------

test("POST /api/essay-writer/open-file mints allowlist strictly from essay_ui_sources_state and enforces desktopFiles + filesystem guards", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-open-file-"));
  try {
    const pdfPath = path.join(dir, "paper.pdf");
    const eventDocxPath = path.join(dir, "essay-draft.docx");
    const readyDocxPath = path.join(dir, "essay-final.docx");
    const unmintedPdfPath = path.join(dir, "secret.pdf");
    const untrustedNotesPdfPath = path.join(dir, "notes-injected.pdf");
    const evilShPath = path.join(dir, "payload.sh");
    const evilAppPath = path.join(dir, "launcher.app");
    const evilExePath = path.join(dir, "run.exe");
    const symlinkPdfPath = path.join(dir, "link.pdf");
    const dirNamedPdfPath = path.join(dir, "folder.pdf");
    const realSubDir = path.join(dir, "real-sub");
    const symSubDir = path.join(dir, "sym-sub");
    const realSubPdfPath = path.join(realSubDir, "nested.pdf");
    const symAncestorPdfPath = path.join(symSubDir, "nested.pdf");

    await writeFile(pdfPath, "%PDF-1.4\n", "utf8");
    await writeFile(eventDocxPath, "PK", "utf8");
    await writeFile(readyDocxPath, "PK", "utf8");
    await writeFile(unmintedPdfPath, "%PDF-1.4\n", "utf8");
    await writeFile(untrustedNotesPdfPath, "%PDF-1.4\n", "utf8");
    await writeFile(evilShPath, "#!/bin/sh\n", "utf8");
    await writeFile(evilAppPath, "app", "utf8");
    await writeFile(evilExePath, "MZ", "utf8");
    await symlink(pdfPath, symlinkPdfPath);
    await mkdir(dirNamedPdfPath);
    await mkdir(realSubDir);
    await writeFile(realSubPdfPath, "%PDF-1.4\n", "utf8");
    await symlink(realSubDir, symSubDir);

    const pdfUri = pathToFileURL(pdfPath).href;
    const eventDocxUri = pathToFileURL(eventDocxPath).href;
    const readyDocxUri = pathToFileURL(readyDocxPath).href;
    const unmintedPdfUri = pathToFileURL(unmintedPdfPath).href;
    const untrustedNotesPdfUri = pathToFileURL(untrustedNotesPdfPath).href;
    const evilShUri = pathToFileURL(evilShPath).href;
    const evilAppUri = pathToFileURL(evilAppPath).href;
    const evilExeUri = pathToFileURL(evilExePath).href;
    const symlinkPdfUri = pathToFileURL(symlinkPdfPath).href;
    const dirNamedPdfUri = pathToFileURL(dirNamedPdfPath).href;
    const symAncestorPdfUri = pathToFileURL(symAncestorPdfPath).href;
    const uncPdfUri = "file://attacker/share/doc.pdf";
    const doubleSlashUncUri = "file:////attacker/share/doc.pdf";

    /** @type {Array<{ req: any, signal: any }>} */
    const openCalls = [];
    let canOpenFlag = true;
    let openImpl = async (req, signal) => {
      openCalls.push({ req, signal });
      return { opened: true };
    };

    const desktopFilesSvc = {
      canOpen: () => canOpenFlag,
      open: (req, signal) => openImpl(req, signal),
    };

    // Use real Python MCP envelope (`structuredContent.data`) AND verify untrusted fields are ignored.
    let sourcesStateResponse = {
      content: [{ type: "text", text: "ok" }],
      isError: false,
      structuredContent: {
        ok: true,
        tool: "essay_ui_sources_state",
        action: "state",
        data: {
          sources: [
            {
              source_id: "S1",
              title: untrustedNotesPdfUri,
              abstract: untrustedNotesPdfUri,
              notes: untrustedNotesPdfUri,
              pdf_file_uri: pdfUri,
            },
            { source_id: "S2", pdf_file_uri: symlinkPdfUri },
            { source_id: "S3", pdf_file_uri: dirNamedPdfUri },
            { source_id: "S4", pdf_file_uri: evilShUri },
            { source_id: "S5", pdf_file_uri: evilAppUri },
            { source_id: "S6", pdf_file_uri: uncPdfUri },
            { source_id: "S7", pdf_file_uri: doubleSlashUncUri },
            // Extension mismatch (.docx in pdf slot) must not be minted.
            { source_id: "S8", pdf_file_uri: readyDocxUri },
            // Symlinked ancestor directory must be refused by realpath ancestor check.
            { source_id: "S9", pdf_file_uri: symAncestorPdfUri },
          ],
          activity: {
            events: [
              {
                summary: untrustedNotesPdfUri,
                deliverables: [
                  { filename: "essay-draft.docx", file_uri: eventDocxUri },
                  { filename: "run.exe", file_uri: evilExeUri },
                ],
              },
            ],
            readiness: {
              deliverables: [{ filename: "essay-final.docx", file_uri: readyDocxUri }],
            },
          },
        },
      },
    };

    let exposeDesktopViaGet = false;
    const ctx = {
      connection: { fetch: { register() {} } },
      tools: {
        registrations: new Map([
          [
            "mcp__essay_writer__essay_ui_sources_state",
            {
              async execute() {
                return sourcesStateResponse;
              },
            },
          ],
        ]),
      },
      get desktopFiles() {
        return exposeDesktopViaGet ? undefined : desktopFilesSvc;
      },
      get(serviceName) {
        if (exposeDesktopViaGet && serviceName === "desktopFiles") {
          return desktopFilesSvc;
        }
        return undefined;
      },
    };

    let nowMs = 1_000;
    const handlers = hostPlugin.createHostHandlers(ctx, { nowFn: () => nowMs });

    const postOpen = (body, headers = { "Content-Type": "application/json" }) => {
      nowMs += 2_000;
      return handlers.handleOpenFile(
        new Request("http://local/api/essay-writer/open-file", {
          method: "POST",
          headers,
          body: typeof body === "string" ? body : JSON.stringify(body),
        }),
      );
    };

    // 1. Method / Content-Type / size / malformed / prototype-pollution checks BEFORE opening.
    const res405 = await handlers.handleOpenFile(
      new Request("http://local/api/essay-writer/open-file", { method: "GET" }),
    );
    assert.equal(res405.status, 405);
    assert.equal(res405.headers.get("cache-control"), "no-store");

    for (const ct of ["", "text/plain", "application/json-evil"]) {
      const res415 = await postOpen({ uri: pdfUri }, ct ? { "Content-Type": ct } : {});
      assert.equal(res415.status, 415, `expected 415 for ${ct}`);
      assert.equal(res415.headers.get("cache-control"), "no-store");
    }

    const hugeBody = JSON.stringify({ uri: "file:///" + "a".repeat(16 * 1024 + 64) + ".pdf" });
    const res413 = await postOpen(hugeBody);
    assert.equal(res413.status, 413);
    assert.equal(res413.headers.get("cache-control"), "no-store");

    for (const badBody of [
      "{not-json",
      "[]",
      '{"uri":123}',
      '{"uri":""}',
      '{"uri":"file:///a.pdf","__proto__":{"polluted":true}}',
      '{"uri":"file:///a.pdf","constructor":"x"}',
      '{"uri":"file:///a.pdf","prototype":{}}',
      '{"uri":"file:///a.pdf","nested":{"__proto__":{"x":1}}}',
    ]) {
      const res400 = await postOpen(badBody);
      assert.equal(res400.status, 400, `expected 400 for ${badBody}`);
      assert.equal(res400.headers.get("cache-control"), "no-store");
    }

    // 2. Before essay_ui_sources_state runs, even a real local PDF is rejected (403).
    const resBeforeMint = await postOpen({ uri: pdfUri });
    assert.equal(resBeforeMint.status, 403);
    assert.equal(openCalls.length, 0);

    // 3. Call essay_ui_sources_state to mint server allowlist entries.
    const toolRes = await handlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    assert.equal(toolRes.status, 200);

    // 4. Valid minted .pdf and .docx succeed, passing realpath + AbortSignal.
    const resPdf = await postOpen({ uri: pdfUri });
    assert.equal(resPdf.status, 200);
    assert.equal(resPdf.headers.get("cache-control"), "no-store");
    assert.equal(resPdf.headers.get("x-content-type-options"), "nosniff");
    assert.deepEqual(await resPdf.json(), { ok: true, opened: true });
    assert.equal(openCalls.length, 1);
    assert.equal(openCalls[0].req.path, await realpath(pdfPath));
    assert.ok(openCalls[0].signal instanceof AbortSignal);

    // Dynamic ctx.get("desktopFiles") lookup also works when ctx.desktopFiles is undefined.
    exposeDesktopViaGet = true;
    const resEventDocx = await postOpen({ uri: eventDocxUri });
    assert.equal(resEventDocx.status, 200);
    assert.deepEqual(await resEventDocx.json(), { ok: true, opened: true });
    assert.equal(openCalls[1].req.path, await realpath(eventDocxPath));

    const resReadyDocx = await postOpen({ uri: readyDocxUri });
    assert.equal(resReadyDocx.status, 200);
    assert.deepEqual(await resReadyDocx.json(), { ok: true, opened: true });
    assert.equal(openCalls[2].req.path, await realpath(readyDocxPath));
    exposeDesktopViaGet = false;

    // 5. Reject unminted, untrusted-field, non-pdf/docx, UNC, symlink, symlinked-ancestor, and directory URIs (all 403).
    const callsBeforeRefusals = openCalls.length;
    for (const badUri of [
      unmintedPdfUri,
      untrustedNotesPdfUri,
      evilShUri,
      evilAppUri,
      evilExeUri,
      uncPdfUri,
      doubleSlashUncUri,
      symlinkPdfUri,
      symAncestorPdfUri,
      dirNamedPdfUri,
    ]) {
      const res403 = await postOpen({ uri: badUri });
      assert.equal(res403.status, 403, `expected 403 for ${badUri}`);
      assert.equal(res403.headers.get("cache-control"), "no-store");
    }
    assert.equal(openCalls.length, callsBeforeRefusals);

    // 6. Opener error returns HTTP 200 { ok: false, isError: true } with a static message (zero raw path/error echo).
    openImpl = async () => {
      throw new Error(
        "Failed to open /Volumes/Data Drive/Documents/Essay Bot/MOD1001/paper.pdf and C:/Users/student/essay.docx\n    at nativeOpen (internal:1:1)",
      );
    };
    const resOpenerErr = await postOpen({ uri: pdfUri });
    assert.equal(resOpenerErr.status, 200);
    assert.equal(resOpenerErr.headers.get("cache-control"), "no-store");
    const errJson = await resOpenerErr.json();
    assert.equal(errJson.ok, false);
    assert.equal(errJson.isError, true);
    assert.equal(errJson.error.code, -32000);
    assert.equal(errJson.error.message, "Could not open file on desktop.");

    // Restore opener.
    openImpl = async (req, signal) => {
      openCalls.push({ req, signal });
      return { opened: true };
    };

    // 7. When desktopFiles.canOpen() === false -> 501 { supported: false, error.code: -32601 }.
    canOpenFlag = false;
    const resCanOpenFalse = await postOpen({ uri: pdfUri });
    assert.equal(resCanOpenFalse.status, 501);
    assert.equal(resCanOpenFalse.headers.get("cache-control"), "no-store");
    const canOpenJson = await resCanOpenFalse.json();
    assert.equal(canOpenJson.supported, false);
    assert.equal(canOpenJson.error.code, -32601);
    canOpenFlag = true;

    // 8. When desktopFiles service is absent (web/headless profile) -> 501.
    const headlessHandlers = hostPlugin.createHostHandlers({
      connection: { fetch: { register() {} } },
      tools: { registrations: new Map() },
    });
    const resHeadless = await headlessHandlers.handleOpenFile(
      new Request("http://local/api/essay-writer/open-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uri: pdfUri }),
      }),
    );
    assert.equal(resHeadless.status, 501);
    assert.equal(resHeadless.headers.get("cache-control"), "no-store");
    assert.equal((await resHeadless.json()).supported, false);

    // 9. clearCache() / dispose clears allowedFileUris -> previously minted URI returns 403.
    handlers.clearCache();
    const resAfterClear = await postOpen({ uri: pdfUri });
    assert.equal(resAfterClear.status, 403);

    // 10. Flat structuredContent (without .data wrapper) also mints URIs when ok !== false.
    sourcesStateResponse = {
      content: [{ type: "text", text: "ok" }],
      isError: false,
      structuredContent: {
        sources: [{ pdf_file_uri: pdfUri }],
        activity: { events: [], readiness: { deliverables: [] } },
      },
    };
    await handlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    const resFlat = await postOpen({ uri: pdfUri });
    assert.equal(resFlat.status, 200);
    assert.deepEqual(await resFlat.json(), { ok: true, opened: true });

    // 11. Opener returning { opened: false } maps to HTTP 200 { ok: false, isError: true }.
    openImpl = async () => ({ opened: false });
    const resOpenedFalse = await postOpen({ uri: pdfUri });
    assert.equal(resOpenedFalse.status, 200);
    const openedFalseJson = await resOpenedFalse.json();
    assert.equal(openedFalseJson.ok, false);
    assert.equal(openedFalseJson.isError, true);
    openImpl = async (req, signal) => {
      openCalls.push({ req, signal });
      return { opened: true };
    };

    // 12. Missing file on disk (even if minted) returns 403.
    const missingPdfUri = pathToFileURL(path.join(dir, "deleted.pdf")).href;
    sourcesStateResponse = {
      content: [{ type: "text", text: "ok" }],
      isError: false,
      structuredContent: { sources: [{ pdf_file_uri: missingPdfUri }] },
    };
    await handlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    assert.equal((await postOpen({ uri: missingPdfUri })).status, 403);

    // 13. Error responses from essay_ui_sources_state (isError: true or ok: false) never mint URIs.
    handlers.clearCache();
    sourcesStateResponse = {
      content: [{ type: "text", text: "err" }],
      isError: true,
      structuredContent: { ok: false, data: { sources: [{ pdf_file_uri: pdfUri }] } },
    };
    await handlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    assert.equal((await postOpen({ uri: pdfUri })).status, 403);

    // 14. validateLocalDocumentUri rejects query/hash/control-char/non-file/UNC bypass shapes.
    for (const bypassUri of [
      "https://example.com/paper.pdf",
      "file://attacker/share/paper.pdf",
      "file:////attacker/share/paper.pdf",
      `${pdfUri}?download=1`,
      `${pdfUri}#page=1`,
      `file:///tmp/bad%00.pdf`,
      `file:///tmp/bad\n.pdf`,
      `file:///tmp/.pdf`,
      `file:///tmp/script.sh`,
    ]) {
      assert.equal(hostPlugin.validateLocalDocumentUri(bypassUri), null, `expected null for ${bypassUri}`);
    }

    // 15. Bounded allowlist evicts oldest entry beyond MAX_ALLOWED_FILE_URIS (2000).
    handlers.clearCache();
    const batch = [{ pdf_file_uri: pdfUri }];
    for (let i = 0; i < hostPlugin.MAX_ALLOWED_FILE_URIS; i += 1) {
      batch.push({ pdf_file_uri: pathToFileURL(path.join(dir, `filler-${i}.pdf`)).href });
    }
    sourcesStateResponse = {
      content: [{ type: "text", text: "ok" }],
      isError: false,
      structuredContent: { sources: batch },
    };
    await handlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    // pdfUri was inserted first and pushed out by 2000 subsequent entries.
    assert.equal((await postOpen({ uri: pdfUri })).status, 403);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("POST /api/essay-writer/open-file resolves optional desktopFiles through ctx.get without tripping a Cordis-gated property", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-open-gated-"));
  try {
    const pdfPath = path.join(dir, "paper.pdf");
    await writeFile(pdfPath, "%PDF-1.4\n", "utf8");
    const pdfUri = pathToFileURL(pdfPath).href;
    const openedPaths = [];
    const desktopFilesSvc = {
      canOpen: () => true,
      async open(request) {
        openedPaths.push(request.path);
        return { opened: true };
      },
    };

    const makeCtx = (desktopFiles) => ({
      connection: { fetch: { register() {} } },
      tools: {
        registrations: new Map([
          [
            "mcp__essay_writer__essay_ui_sources_state",
            {
              async execute() {
                return {
                  content: [{ type: "text", text: "ok" }],
                  isError: false,
                  structuredContent: { ok: true, data: { sources: [{ pdf_file_uri: pdfUri }] } },
                };
              },
            },
          ],
        ]),
      },
      get(serviceName) {
        return serviceName === "desktopFiles" ? desktopFiles : undefined;
      },
      get desktopFiles() {
        throw new Error('cannot get property "desktopFiles" without inject');
      },
    });

    const handlers = hostPlugin.createHostHandlers(makeCtx(desktopFilesSvc));
    const mint = await handlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    assert.equal(mint.status, 200);

    const openRequest = () =>
      new Request("http://local/api/essay-writer/open-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uri: pdfUri }),
      });
    const opened = await handlers.handleOpenFile(openRequest());
    assert.equal(opened.status, 200);
    assert.deepEqual(await opened.json(), { ok: true, opened: true });
    assert.deepEqual(openedPaths, [await realpath(pdfPath)]);

    // Optional-service absence must stay a clean 501 (-32601), not a rejected route.
    const unavailable = hostPlugin.createHostHandlers(makeCtx(undefined));
    const unavailableRes = await unavailable.handleOpenFile(openRequest());
    assert.equal(unavailableRes.status, 501);
    assert.equal(unavailableRes.headers.get("cache-control"), "no-store");
    const unavailableJson = await unavailableRes.json();
    assert.equal(unavailableJson.supported, false);
    assert.equal(unavailableJson.error.code, -32601);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("client bridge forwards com.google.antigravity/toggle-aux-pane to api/essay-writer/open-file and maps 501/200/errors", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge } = plugin._internals;

  /** @type {any[]} */
  const posted = [];
  const iframeWin = {
    postMessage(data) {
      posted.push(data);
    },
  };

  /** @type {Array<{ url: string, init: any }>} */
  const fetchCalls = [];
  /** @type {(url: string, init: any) => Promise<Response>} */
  let nextFetch = async () =>
    new Response(JSON.stringify({ ok: true, opened: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });

  const bridge = createRpcBridge({
    ctx: { inject() {} },
    getIframeWindow: () => iframeWin,
    getSessionId: () => "s1",
    fetchFn: (url, init) => {
      fetchCalls.push({ url: String(url), init });
      return nextFetch(String(url), init);
    },
  });

  // 1. Invalid params -> JSON-RPC -32602 without calling fetch.
  for (const [id, params] of [
    [1, null],
    [2, { tabType: "other", uri: "file:///tmp/a.pdf" }],
    [3, { tabType: "fileView", uri: "https://example.com/a.pdf" }],
    [4, { tabType: "fileView", uri: "file:///" + "a".repeat(4100) + ".pdf" }],
  ]) {
    const before = posted.length;
    await bridge.handleMessageEvent({
      source: iframeWin,
      origin: "null",
      data: { jsonrpc: "2.0", id, method: "com.google.antigravity/toggle-aux-pane", params },
    });
    assert.equal(posted[before].id, id);
    assert.equal(posted[before].error.code, -32602);
  }
  assert.equal(fetchCalls.length, 0);

  // 2. Host returns 501 (desktopFiles unavailable / canOpen() false) -> JSON-RPC -32601.
  nextFetch = async () =>
    new Response(
      JSON.stringify({
        supported: false,
        error: { code: -32601, message: "Desktop file opening is not available in this host." },
      }),
      { status: 501, headers: { "Content-Type": "application/json" } },
    );
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "open-501",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/paper.pdf" },
    },
  });
  assert.equal(fetchCalls.length, 1);
  assert.equal(fetchCalls[0].url, "api/essay-writer/open-file");
  assert.equal(fetchCalls[0].init.method, "POST");
  assert.equal(fetchCalls[0].init.headers["Content-Type"], "application/json");
  assert.deepEqual(JSON.parse(fetchCalls[0].init.body), { uri: "file:///tmp/paper.pdf" });
  const r501 = posted.find((m) => m.id === "open-501");
  assert.equal(r501.error.code, -32601);

  // 3. Host returns 200 { ok: true, opened: true } -> { result: { isError: false } }.
  nextFetch = async () =>
    new Response(JSON.stringify({ ok: true, opened: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "open-ok",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/essay.docx" },
    },
  });
  assert.deepEqual(
    posted.find((m) => m.id === "open-ok"),
    { jsonrpc: "2.0", id: "open-ok", result: { isError: false } },
  );

  // 4. Host returns 403 / 200 { ok: false, isError: true } / network error -> { result: { isError: true } }.
  nextFetch = async () =>
    new Response(JSON.stringify({ ok: false, isError: true, error: { code: -32602, message: "Denied" } }), {
      status: 403,
      headers: { "Content-Type": "application/json" },
    });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "open-403",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/unminted.pdf" },
    },
  });
  assert.deepEqual(
    posted.find((m) => m.id === "open-403"),
    { jsonrpc: "2.0", id: "open-403", result: { isError: true } },
  );

  nextFetch = async () =>
    new Response(JSON.stringify({ ok: false, isError: true, error: { code: -32000, message: "Failed" } }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "open-fail",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/broken.pdf" },
    },
  });
  assert.deepEqual(
    posted.find((m) => m.id === "open-fail"),
    { jsonrpc: "2.0", id: "open-fail", result: { isError: true } },
  );

  nextFetch = async () => {
    throw new Error("network down");
  };
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "open-net",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/net.pdf" },
    },
  });
  assert.deepEqual(
    posted.find((m) => m.id === "open-net"),
    { jsonrpc: "2.0", id: "open-net", result: { isError: true } },
  );

  // 5. Per-URI in-flight guard suppresses duplicate rapid clicks for the same URI.
  /** @type {((res: Response) => void) | null} */
  let releaseOpen = null;
  const callsBeforeDup = fetchCalls.length;
  nextFetch = () =>
    new Promise((resolve) => {
      releaseOpen = resolve;
    });
  const firstOpen = bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "dup-1",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/double-click.pdf" },
    },
  });
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: {
      jsonrpc: "2.0",
      id: "dup-2",
      method: "com.google.antigravity/toggle-aux-pane",
      params: { tabType: "fileView", uri: "file:///tmp/double-click.pdf" },
    },
  });
  assert.equal(fetchCalls.length, callsBeforeDup + 1, "duplicate in-flight open must not spawn second fetch");
  assert.deepEqual(
    posted.find((m) => m.id === "dup-2"),
    { jsonrpc: "2.0", id: "dup-2", result: { isError: false } },
  );
  releaseOpen(
    new Response(JSON.stringify({ ok: true, opened: true }), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    }),
  );
  await firstOpen;
  assert.deepEqual(
    posted.find((m) => m.id === "dup-1"),
    { jsonrpc: "2.0", id: "dup-1", result: { isError: false } },
  );

  bridge.dispose();
});

test("apply(ctx) dispose hook clears allowedFileUris and host open-file enforces concurrency and rate limits", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-open-dispose-"));
  try {
    const pdfPath = path.join(dir, "paper.pdf");
    await writeFile(pdfPath, "%PDF-1.4\n", "utf8");
    const pdfUri = pathToFileURL(pdfPath).href;

    // 1. Exercise apply(ctx) -> mint via registered tools/call -> open 200 -> dispose -> open 403.
    /** @type {Map<string, any>} */
    const routes = new Map();
    /** @type {Record<string, Function>} */
    const hooks = {};
    const applyCtx = {
      connection: {
        fetch: {
          register(cfg) {
            routes.set(cfg.path, cfg.fetch);
          },
        },
      },
      tools: {
        registrations: new Map([
          [
            "mcp__essay_writer__essay_ui_sources_state",
            {
              async execute() {
                return {
                  content: [{ type: "text", text: "ok" }],
                  isError: false,
                  structuredContent: { ok: true, data: { sources: [{ pdf_file_uri: pdfUri }] } },
                };
              },
            },
          ],
        ]),
      },
      desktopFiles: {
        canOpen: () => true,
        async open() {
          return { opened: true };
        },
      },
      on(event, listener) {
        hooks[event] = listener;
      },
    };

    hostPlugin.apply(applyCtx);
    const toolsRoute = routes.get("/api/essay-writer/tools/call");
    const openRoute = routes.get("/api/essay-writer/open-file");
    assert.equal(typeof toolsRoute, "function");
    assert.equal(typeof openRoute, "function");
    assert.equal(typeof hooks.dispose, "function");

    const mintRes = await toolsRoute(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );
    assert.equal(mintRes.status, 200);

    const openBeforeDispose = await openRoute(
      new Request("http://local/api/essay-writer/open-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uri: pdfUri }),
      }),
    );
    assert.equal(openBeforeDispose.status, 200);
    assert.deepEqual(await openBeforeDispose.json(), { ok: true, opened: true });

    hooks.dispose();

    const openAfterDispose = await openRoute(
      new Request("http://local/api/essay-writer/open-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uri: pdfUri }),
      }),
    );
    assert.equal(openAfterDispose.status, 403);

    // 2. Host concurrency cap (MAX_OPEN_FILE_CONCURRENT = 4) and rate limit (10 per 10s -> 429).
    /** @type {Array<() => void>} */
    const releasers = [];
    let holdOpen = true;
    let nowMs = 5_000;
    const limitHandlers = hostPlugin.createHostHandlers(
      {
        connection: { fetch: { register() {} } },
        tools: {
          registrations: new Map([
            [
              "mcp__essay_writer__essay_ui_sources_state",
              {
                async execute() {
                  return {
                    content: [{ type: "text", text: "ok" }],
                    isError: false,
                    structuredContent: { sources: [{ pdf_file_uri: pdfUri }] },
                  };
                },
              },
            ],
          ]),
        },
        desktopFiles: {
          canOpen: () => true,
          open() {
            if (!holdOpen) {
              return Promise.resolve({ opened: true });
            }
            return new Promise((resolve) => {
              releasers.push(() => resolve({ opened: true }));
            });
          },
        },
      },
      { nowFn: () => nowMs },
    );

    await limitHandlers.handleToolCall(
      new Request("http://local/api/essay-writer/tools/call", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: "essay_ui_sources_state", arguments: {} }),
      }),
    );

    const makeOpenReq = () =>
      new Request("http://local/api/essay-writer/open-file", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ uri: pdfUri }),
      });

    // Launch 4 concurrent opens (all held inside desktopFiles.open).
    const inflight = [
      limitHandlers.handleOpenFile(makeOpenReq()),
      limitHandlers.handleOpenFile(makeOpenReq()),
      limitHandlers.handleOpenFile(makeOpenReq()),
      limitHandlers.handleOpenFile(makeOpenReq()),
    ];
    // 5th concurrent request returns 429 immediately.
    const res5th = await limitHandlers.handleOpenFile(makeOpenReq());
    assert.equal(res5th.status, 429);
    assert.equal(res5th.headers.get("cache-control"), "no-store");
    const json5th = await res5th.json();
    assert.equal(json5th.ok, false);
    assert.equal(json5th.isError, true);

    // Wait for held opens to reach desktopFiles.open, then release all 4.
    while (releasers.length < 4) {
      await new Promise((r) => setTimeout(r, 1));
    }
    for (const release of releasers) {
      release();
    }
    const done4 = await Promise.all(inflight);
    for (const res of done4) {
      assert.equal(res.status, 200);
    }

    // Sliding-window rate limit: 4 already used at t=5000; 6 more succeed, 11th returns 429.
    holdOpen = false;
    for (let i = 0; i < 6; i += 1) {
      const res = await limitHandlers.handleOpenFile(makeOpenReq());
      assert.equal(res.status, 200, `expected 200 for request ${i + 5}`);
    }
    const res11th = await limitHandlers.handleOpenFile(makeOpenReq());
    assert.equal(res11th.status, 429);

    // Advancing clock past 10s window permits opening again.
    nowMs += hostPlugin.OPEN_FILE_RATE_WINDOW_MS + 1;
    const resAfterWindow = await limitHandlers.handleOpenFile(makeOpenReq());
    assert.equal(resAfterWindow.status, 200);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("client bridge toggle-aux-pane enforces concurrency cap, per-URI cooldown, and sliding-window rate limit", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge } = plugin._internals;

  /** @type {any[]} */
  const posted = [];
  const iframeWin = {
    postMessage(data) {
      posted.push(data);
    },
  };
  let nowMs = 10_000;
  let fetchCount = 0;
  /** @type {Array<(res: Response) => void>} */
  const pendingFetches = [];
  let holdFetches = true;

  const bridge = createRpcBridge({
    ctx: { inject() {} },
    getIframeWindow: () => iframeWin,
    getSessionId: () => "s1",
    nowFn: () => nowMs,
    fetchFn() {
      fetchCount += 1;
      if (!holdFetches) {
        return Promise.resolve(
          new Response(JSON.stringify({ ok: true, opened: true }), {
            status: 200,
            headers: { "Content-Type": "application/json" },
          }),
        );
      }
      return new Promise((resolve) => {
        pendingFetches.push(resolve);
      });
    },
  });

  const sendOpen = (id, uri) =>
    bridge.handleMessageEvent({
      source: iframeWin,
      origin: "null",
      data: {
        jsonrpc: "2.0",
        id,
        method: "com.google.antigravity/toggle-aux-pane",
        params: { tabType: "fileView", uri },
      },
    });

  // 1. Concurrency cap (max 2 concurrent distinct URIs -> 3rd returns { isError: true } without fetch).
  const p1 = sendOpen("c1", "file:///tmp/a.pdf");
  const p2 = sendOpen("c2", "file:///tmp/b.pdf");
  await sendOpen("c3", "file:///tmp/c.pdf");
  assert.equal(fetchCount, 2);
  assert.deepEqual(
    posted.find((m) => m.id === "c3"),
    { jsonrpc: "2.0", id: "c3", result: { isError: true } },
  );

  for (const resolve of pendingFetches) {
    resolve(
      new Response(JSON.stringify({ ok: true, opened: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
  }
  await Promise.all([p1, p2]);
  assert.deepEqual(
    posted.find((m) => m.id === "c1"),
    { jsonrpc: "2.0", id: "c1", result: { isError: false } },
  );

  // 2. Per-URI cooldown (500 ms): reopening a.pdf after 100 ms is throttled without fetch.
  holdFetches = false;
  nowMs += 100;
  await sendOpen("cool-1", "file:///tmp/a.pdf");
  assert.equal(fetchCount, 2);
  assert.deepEqual(
    posted.find((m) => m.id === "cool-1"),
    { jsonrpc: "2.0", id: "cool-1", result: { isError: true } },
  );

  // After 500 ms cooldown elapses, a.pdf succeeds again (3rd in window).
  nowMs += 500;
  await sendOpen("cool-ok", "file:///tmp/a.pdf");
  assert.equal(fetchCount, 3);
  assert.deepEqual(
    posted.find((m) => m.id === "cool-ok"),
    { jsonrpc: "2.0", id: "cool-ok", result: { isError: false } },
  );

  // 3. Sliding-window rate limit (max 6 per 10_000 ms): 3 more succeed, 7th returns { isError: true }.
  await sendOpen("r4", "file:///tmp/d.pdf");
  await sendOpen("r5", "file:///tmp/e.pdf");
  await sendOpen("r6", "file:///tmp/f.pdf");
  assert.equal(fetchCount, 6);
  await sendOpen("r7", "file:///tmp/g.pdf");
  assert.equal(fetchCount, 6);
  assert.deepEqual(
    posted.find((m) => m.id === "r7"),
    { jsonrpc: "2.0", id: "r7", result: { isError: true } },
  );

  // Advancing past 10_000 ms window permits opening again.
  nowMs += 10_001;
  await sendOpen("r8", "file:///tmp/g.pdf");
  assert.equal(fetchCount, 7);
  assert.deepEqual(
    posted.find((m) => m.id === "r8"),
    { jsonrpc: "2.0", id: "r8", result: { isError: false } },
  );

  bridge.dispose();
});

test("EssayWriterPane uses stable useChat(selector), prioritizes slotProps.sessionId, sizes flex iframe, handles hook throws, and wraps in PaneErrorBoundary", async () => {
  /** @type {Array<{ fn: () => (void | (() => void)), deps?: unknown[] }>} */
  let effects = [];
  /** @type {unknown[]} */
  let stateValues = ["<html><head></head><body>ok</body></html>", null, 0];
  let stateCursor = 0;

  class FakeComponent {
    /** @param {any} props */
    constructor(props) {
      this.props = props;
      this.state = {};
    }
    /** @param {any} updater */
    setState(updater) {
      const patch = typeof updater === "function" ? updater(this.state, this.props) : updater;
      this.state = { ...this.state, ...patch };
    }
  }

  const FRAGMENT_SYMBOL = Symbol("Fragment");
  const fakeReact = {
    Component: FakeComponent,
    Fragment: FRAGMENT_SYMBOL,
    createElement(type, props, ...children) {
      return {
        type,
        props: {
          ...(props || {}),
          ...(children.length === 1
            ? { children: children[0] }
            : children.length > 1
              ? { children }
              : {}),
        },
        children,
      };
    },
    useState(init) {
      const idx = stateCursor++;
      const val = idx < stateValues.length ? stateValues[idx] : init;
      return [val, () => {}];
    },
    useRef(init) {
      return { current: init };
    },
    useEffect(fn, deps) {
      effects.push({ fn, deps });
    },
  };

  const plugin = clientModule.createEssayWriterClientPlugin((id) => {
    assert.equal(id, "react");
    return fakeReact;
  });

  /** @type {any[]} */
  const prompts = [];
  /** @type {any} */
  let paneRender = null;
  const clientCtx = {
    remote: {
      session: {
        async prompt(payload) {
          prompts.push(payload);
        },
      },
    },
    inject(_services, cb) {
      cb({
        remote: this.remote,
        sidebarRightTabs: { register() {} },
        slots: {
          inject(slotName, factory) {
            const res = factory();
            if (slotName === "sidebar.right.pane.tab") {
              paneRender = res.renderFn;
            }
          },
          register(cfg, renderFn) {
            return { cfg, renderFn };
          },
        },
      });
    },
  };

  plugin.apply(clientCtx);
  assert.equal(typeof paneRender, "function");

  // 1. Strict DSH 0.3.0-rc.4 useChat(selector) throws TypeError when called without a selector.
  /** @type {Function[]} */
  const seenSelectors = [];
  const strictUseChat = (selector) => {
    if (typeof selector !== "function") {
      throw new TypeError("selector is not a function");
    }
    seenSelectors.push(selector);
    return selector({
      sessionId: "stale-chat-state-session",
      nodes: new Map(),
    });
  };

  const wrappedEl = paneRender({
    sessionId: "dsh-slot-session-42",
    useChat: strictUseChat,
    useTabInfo: () => ({ tab: { visible: true } }),
  });

  // Must be wrapped in a React.Component error boundary when React.Component exists.
  assert.equal(typeof wrappedEl.type, "function");
  assert.ok(wrappedEl.type.prototype instanceof FakeComponent, "pane must be wrapped in PaneErrorBoundary");
  const boundaryInst = new wrappedEl.type(wrappedEl.props);
  const boundaryRendered = boundaryInst.render();
  const paneEl = boundaryRendered.type === FRAGMENT_SYMBOL ? boundaryRendered.children[0] : boundaryRendered;

  // Render EssayWriterPane twice and verify selector identity is module-stable.
  stateCursor = 0;
  effects = [];
  const iframe1 = paneEl.type(paneEl.props);
  stateCursor = 0;
  const iframe2 = paneEl.type(paneEl.props);

  assert.equal(seenSelectors.length, 2);
  assert.strictEqual(seenSelectors[0], seenSelectors[1], "useChat selector must be module-stable");

  assert.equal(iframe1.type, "iframe");
  assert.equal(iframe1.props.sandbox, "allow-scripts");
  assert.equal(iframe1.props.src, undefined);
  assert.equal(iframe1.props.srcDoc, "<html><head></head><body>ok</body></html>");
  assert.equal(iframe1.props.style.width, "100%");
  assert.equal(iframe1.props.style.height, "100%");
  assert.equal(iframe1.props.style.flex, "1 1 auto");
  assert.equal(iframe1.props.style.minHeight, 0);
  assert.equal(iframe2.type, "iframe");

  // 2. Verify live bridge receives slotProps.sessionId ("dsh-slot-session-42") over chatState.sessionId.
  /** @type {any[]} */
  const posted = [];
  const fakeIframeWin = { postMessage(data) { posted.push(data); } };
  iframe1.props.ref.current = { contentWindow: fakeIframeWin };

  /** @type {Array<(ev: any) => void>} */
  const msgListeners = [];
  const prevWindow = globalThis.window;
  const prevDocument = globalThis.document;
  globalThis.window = /** @type {any} */ ({
    addEventListener(type, fn) {
      if (type === "message") msgListeners.push(fn);
    },
    removeEventListener() {},
    getComputedStyle() {
      return { getPropertyValue: () => "", color: "" };
    },
  });
  globalThis.document = /** @type {any} */ ({
    body: {
      hasAttribute: () => false,
      getAttribute: () => null,
      appendChild() {},
    },
    documentElement: {
      hasAttribute: () => false,
      getAttribute: () => null,
    },
    createElement() {
      return { style: {}, remove() {} };
    },
  });

  let bridgeCleanup = null;
  try {
    // effects[0] is fetchUiHtml, effects[1] is createRpcBridge.
    bridgeCleanup = effects[1].fn();
    assert.equal(msgListeners.length, 1);
    msgListeners[0]({
      source: fakeIframeWin,
      origin: "null",
      data: {
        jsonrpc: "2.0",
        id: "msg-slot-sess",
        method: "ui/message",
        params: { role: "user", content: [{ type: "text", text: "Check slot sessionId" }] },
      },
    });
    // Flush microtasks for async handleMessageEvent.
    await new Promise((r) => setTimeout(r, 0));
    assert.equal(prompts.length, 1);
    assert.equal(prompts[0].sessionId, "dsh-slot-session-42");
    assert.deepEqual(
      posted.find((m) => m.id === "msg-slot-sess"),
      { jsonrpc: "2.0", id: "msg-slot-sess", result: {} },
    );
  } finally {
    if (typeof bridgeCleanup === "function") {
      bridgeCleanup();
    }
    if (prevWindow === undefined) {
      delete globalThis.window;
    } else {
      globalThis.window = prevWindow;
    }
    if (prevDocument === undefined) {
      delete globalThis.document;
    } else {
      globalThis.document = prevDocument;
    }
  }

  // 3. Throwing useChat / useTabInfo (e.g. transiently uncommitted tab) must NOT crash render.
  stateCursor = 0;
  const wrappedThrowEl = paneRender({
    sessionId: "sess-after-throw",
    useChat() {
      throw new Error("store not ready");
    },
    useTabInfo() {
      throw new Error("tab uncommitted");
    },
  });
  const throwBoundaryInst = new wrappedThrowEl.type(wrappedThrowEl.props);
  const throwBoundaryRendered = throwBoundaryInst.render();
  const throwPaneEl =
    throwBoundaryRendered.type === FRAGMENT_SYMBOL ? throwBoundaryRendered.children[0] : throwBoundaryRendered;
  const renderedAfterThrow = throwPaneEl.type(throwPaneEl.props);
  assert.equal(renderedAfterThrow.type, "iframe");

  // 4. PaneErrorBoundary catches render errors, displays fallback + Retry button, and resets on Retry.
  const derived = wrappedEl.type.getDerivedStateFromError(new Error("boom"));
  assert.deepEqual(derived, { hasError: true });
  boundaryInst.setState(derived);
  const fallbackTree = boundaryInst.render();
  assert.equal(fallbackTree.type, "div");
  const retryBtn = fallbackTree.children.find((c) => c && c.type === "button");
  assert.ok(retryBtn, "fallback must include a Retry button");
  assert.equal(retryBtn.children[0], "Retry");
  retryBtn.props.onClick();
  assert.equal(boundaryInst.state.hasError, false);
  assert.equal(boundaryInst.state.retryKey, 1);
});

test("collectCompletedToolEvents supports DSH 0.3.0-rc.4 nodes Map, nodes Array, and legacy.nodes", () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { collectCompletedToolEvents } = plugin._internals;

  // 1. DSH nodes: Map with kind="tool-call" and data.root.phase.
  const nodesMap = new Map([
    [
      "n1",
      {
        id: "n1",
        kind: "tool-call",
        data: {
          root: {
            callId: "call-draft-end",
            name: "mcp__essay_writer__essay_draft",
            phase: "end",
            args: { essay_id: "MOD2001" },
          },
        },
      },
    ],
    [
      "n2",
      {
        id: "n2",
        kind: "tool-call",
        data: {
          root: {
            callId: "call-draft-start",
            name: "mcp__essay_writer__essay_draft",
            phase: "start",
            args: { essay_id: "MOD2001" },
          },
        },
      },
    ],
    [
      "n3",
      {
        id: "n3",
        kind: "tool-call",
        data: {
          root: {
            callId: "call-review-done",
            toolName: "mcp__essay_reviewer__essay_review",
            phase: "done",
          },
        },
      },
    ],
    [
      "n4",
      {
        id: "n4",
        kind: "tool-call",
        data: {
          root: {
            callId: "call-subagent-err",
            name: "subagent",
            phase: "error",
          },
        },
      },
    ],
    [
      "n5",
      {
        id: "n5",
        kind: "tool-call",
        data: {
          root: {
            callId: "call-ui-self",
            name: "mcp__essay_writer__essay_ui_sources_state",
            phase: "end",
          },
        },
      },
    ],
  ]);

  const mapEvents = collectCompletedToolEvents({ nodes: nodesMap });
  assert.deepEqual(mapEvents, [
    {
      key: "call-draft-end:mcp__essay_writer__essay_draft",
      toolName: "mcp__essay_writer__essay_draft",
      essayId: "MOD2001",
    },
    {
      key: "call-review-done:mcp__essay_reviewer__essay_review",
      toolName: "mcp__essay_reviewer__essay_review",
      essayId: null,
    },
    {
      key: "call-subagent-err:subagent",
      toolName: "subagent",
      essayId: null,
    },
  ]);

  // 2. DSH nodes: Array + legacy.nodes: Array (including data.root, toolCalls, and content blocks).
  const legacyAndArrayEvents = collectCompletedToolEvents({
    nodes: [
      {
        kind: "tool-call",
        data: {
          root: {
            callId: "arr-1",
            name: "mcp__essay_writer__essay_research",
            phase: "result",
          },
        },
      },
    ],
    legacy: {
      nodes: [
        {
          id: "leg-1",
          kind: "tool-call",
          data: {
            root: {
              callId: "leg-call-1",
              name: "mcp__essay_writer__essay_compile",
              phase: "completed",
              structuredContent: { essay_id: "MOD3002" },
            },
          },
        },
        {
          id: "leg-2",
          toolCalls: [
            {
              id: "leg-tc-1",
              name: "workflow",
              status: "completed",
            },
          ],
          content: [
            {
              type: "tool_result",
              toolCallId: "leg-part-1",
              toolName: "mcp__essay_writer__essay_project",
              output: { essay_id: "MOD3003" },
            },
          ],
        },
      ],
    },
  });

  assert.deepEqual(legacyAndArrayEvents, [
    {
      key: "arr-1:mcp__essay_writer__essay_research",
      toolName: "mcp__essay_writer__essay_research",
      essayId: null,
    },
    {
      key: "leg-call-1:mcp__essay_writer__essay_compile",
      toolName: "mcp__essay_writer__essay_compile",
      essayId: "MOD3002",
    },
    {
      key: "leg-tc-1:workflow",
      toolName: "workflow",
      essayId: null,
    },
    {
      key: "leg-part-1:mcp__essay_writer__essay_project",
      toolName: "mcp__essay_writer__essay_project",
      essayId: "MOD3003",
    },
  ]);
});

test("collectCompletedToolEvents reads live ChatSnapshot nodes.values() and settled tool-result roots", () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { collectCompletedToolEvents } = plugin._internals;

  const liveSnapshot = {
    nodes: {
      values() {
        return [
          {
            id: "node-running",
            kind: "tool-call",
            data: {
              root: {
                phase: "preparing",
                callId: "call-running",
                name: "mcp__essay_writer__essay_draft",
              },
            },
          },
          {
            id: "node-draft",
            kind: "tool-call",
            data: {
              root: {
                kind: "tool-result",
                callId: "call-draft",
                name: "mcp__essay_writer__essay_draft",
                call: {
                  name: "mcp__essay_writer__essay_draft",
                  argsRaw: JSON.stringify({ essay_id: "MOD2001", action: "load" }),
                },
                content: [],
                isError: false,
              },
            },
          },
          {
            id: "node-reviewer",
            kind: "tool-call",
            data: {
              root: {
                kind: "tool-result",
                callId: "call-reviewer",
                name: "mcp__essay_reviewer__essay_review",
                call: { name: "mcp__essay_reviewer__essay_review", argsRaw: "{}" },
                content: [],
                isError: false,
              },
            },
          },
          {
            id: "node-subagent",
            kind: "tool-call",
            data: {
              root: {
                kind: "tool-result",
                callId: "call-subagent",
                name: "subagent",
                call: { name: "subagent", argsRaw: "{}" },
                content: [],
                isError: false,
              },
            },
          },
          {
            id: "node-self",
            kind: "tool-call",
            data: {
              root: {
                kind: "tool-result",
                callId: "call-self",
                name: "mcp__essay_writer__essay_ui_sources_state",
                content: [],
                isError: false,
              },
            },
          },
        ];
      },
    },
    legacy: { nodes: [] },
  };

  assert.deepEqual(collectCompletedToolEvents(liveSnapshot), [
    {
      key: "call-draft:mcp__essay_writer__essay_draft",
      toolName: "mcp__essay_writer__essay_draft",
      essayId: "MOD2001",
    },
    {
      key: "call-reviewer:mcp__essay_reviewer__essay_review",
      toolName: "mcp__essay_reviewer__essay_review",
      essayId: null,
    },
    {
      key: "call-subagent:subagent",
      toolName: "subagent",
      essayId: null,
    },
  ]);

  // Existing Map and legacy projections remain supported.
  const mapSnapshot = new Map([
    [
      "m1",
      {
        id: "m1",
        data: {
          root: {
            kind: "tool-result",
            callId: "call-map",
            name: "workflow",
            content: [],
            isError: false,
          },
        },
      },
    ],
  ]);
  assert.deepEqual(collectCompletedToolEvents({ nodes: mapSnapshot }), [
    {
      key: "call-map:workflow",
      toolName: "workflow",
      essayId: null,
    },
  ]);
});

test("client.cjs apply(ctx) and ctx.inject return composite reverse-order disposers for clean plugin reload", () => {
  const fakeReact = {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children };
    },
  };
  const plugin = clientModule.createEssayWriterClientPlugin(() => fakeReact);

  /** @type {string[]} */
  const disposed = [];
  /** @type {string[][]} */
  const injectedSets = [];
  /** @type {(() => void) | undefined} */
  let tabsInnerCleanup;
  /** @type {(() => void) | undefined} */
  let remoteInnerCleanup;

  const clientCtx = {
    inject(services, cb) {
      const list = Array.from(services);
      injectedSets.push(list);
      if (list.includes("remote")) {
        remoteInnerCleanup = cb({ remote: { session: { async prompt() {} } } });
        return () => {
          disposed.push("ctx.inject:remote");
          if (typeof remoteInnerCleanup === "function") {
            remoteInnerCleanup();
          }
        };
      }
      tabsInnerCleanup = cb({
        sidebarRightTabs: {
          register() {
            return () => {
              disposed.push("sidebarRightTabs.register");
            };
          },
        },
        slots: {
          inject(slotName, factory) {
            factory();
            return () => {
              disposed.push(`slots.inject:${slotName}`);
              if (slotName === "sidebar.right.pane.tab") {
                throw new Error("simulated disposer error must not block remaining disposers");
              }
            };
          },
          register() {
            return () => {};
          },
        },
      });
      return () => {
        disposed.push("ctx.inject:tabs");
        if (typeof tabsInnerCleanup === "function") {
          tabsInnerCleanup();
        }
        throw new Error("simulated outer disposer error must not block remote cleanup");
      };
    },
  };

  const applyDisposer = plugin.apply(clientCtx);
  assert.deepEqual(injectedSets, [
    ["remote", "remote.session"],
    ["sidebarRightTabs", "slots"],
  ]);
  assert.equal(typeof remoteInnerCleanup, "function", "remote inject must return a cleanup disposer");
  assert.equal(typeof tabsInnerCleanup, "function", "tabs inject must return a cleanup disposer");
  assert.equal(typeof applyDisposer, "function", "apply(ctx) must return a composite disposer");

  applyDisposer();
  assert.deepEqual(disposed, [
    "ctx.inject:tabs",
    "slots.inject:sidebar.right.pane.tab.title",
    "slots.inject:sidebar.right.pane.tab",
    "sidebarRightTabs.register",
    "ctx.inject:remote",
  ]);

  // Calling applyDisposer or inner cleanups again is idempotent (no duplicate disposal).
  disposed.length = 0;
  applyDisposer();
  tabsInnerCleanup();
  assert.deepEqual(disposed, []);
});

test("client.cjs mounts sidebar tab even when optional remote.session service is missing, and clears remoteSession on dispose", async () => {
  /** @type {any[]} */
  const effects = [];
  const stateValues = ["<html><head></head><body>ok</body></html>", null, 0];
  let stateCursor = 0;
  const fakeReact = {
    createElement(type, props, ...children) {
      return { type, props: props || {}, children };
    },
    useState(init) {
      const idx = stateCursor++;
      return [idx < stateValues.length ? stateValues[idx] : init, () => {}];
    },
    useRef(init) {
      return { current: init };
    },
    useEffect(fn, deps) {
      effects.push({ fn, deps });
    },
  };

  const plugin = clientModule.createEssayWriterClientPlugin(() => fakeReact);

  let tabsRegistered = 0;
  let paneRender = null;
  /** @type {(() => void) | null} */
  let remoteCleanup = null;
  let remotePresent = false;

  const makeCtx = () => ({
    inject(services, cb) {
      const list = Array.from(services);
      if (list.includes("remote")) {
        if (remotePresent) {
          remoteCleanup = cb({ remote: { session: { async prompt() { return { ok: true }; } } } }) || null;
          return () => {
            if (typeof remoteCleanup === "function") remoteCleanup();
          };
        }
        // Host does not provide remote.session: callback never fires.
        return () => {};
      }
      const cleanup = cb({
        sidebarRightTabs: {
          register() {
            tabsRegistered += 1;
            return () => {};
          },
        },
        slots: {
          inject(slotName, factory) {
            const res = factory();
            if (slotName === "sidebar.right.pane.tab") {
              paneRender = res.renderFn;
            }
            return () => {};
          },
          register(cfg, renderFn) {
            return { cfg, renderFn };
          },
        },
      });
      return () => {
        if (typeof cleanup === "function") cleanup();
      };
    },
  });

  // Case A: remote.session missing -> tab STILL registers and ui/initialize omits hostCapabilities.message.
  const disposeMissing = plugin.apply(makeCtx());
  assert.equal(tabsRegistered, 1, "sidebar tab must mount even without remote.session");
  assert.equal(typeof paneRender, "function");

  const posted = [];
  const iframeWin = { postMessage(data) { posted.push(data); } };
  const msgListeners = [];
  const prevWindow = globalThis.window;
  const prevDocument = globalThis.document;
  globalThis.window = /** @type {any} */ ({
    addEventListener(type, fn) {
      if (type === "message") msgListeners.push(fn);
    },
    removeEventListener() {},
    getComputedStyle() {
      return { getPropertyValue: () => "", color: "" };
    },
  });
  globalThis.document = /** @type {any} */ ({
    body: { hasAttribute: () => false, getAttribute: () => null, appendChild() {} },
    documentElement: { hasAttribute: () => false, getAttribute: () => null },
    createElement() {
      return { style: {}, remove() {} };
    },
  });

  let bridgeCleanup = null;
  try {
    stateCursor = 0;
    effects.length = 0;
    const paneEl = paneRender({ sessionId: "s1" });
    const rendered = paneEl.type(paneEl.props);
    rendered.props.ref.current = { contentWindow: iframeWin };
    bridgeCleanup = effects[1].fn();

    msgListeners[0]({
      source: iframeWin,
      origin: "null",
      data: { jsonrpc: "2.0", id: "init-no-remote", method: "ui/initialize", params: {} },
    });
    await new Promise((r) => setTimeout(r, 0));
    const initResp = posted.find((m) => m.id === "init-no-remote");
    assert.ok(initResp);
    assert.equal("message" in initResp.result.hostCapabilities, false);

    // Case B: remote.session present -> synchronously available, then cleared on remote cleanup.
    if (typeof bridgeCleanup === "function") bridgeCleanup();
    disposeMissing();

    remotePresent = true;
    paneRender = null;
    posted.length = 0;
    msgListeners.length = 0;
    effects.length = 0;
    const disposePresent = plugin.apply(makeCtx());
    stateCursor = 0;
    const paneEl2 = paneRender({ sessionId: "s1" });
    const rendered2 = paneEl2.type(paneEl2.props);
    rendered2.props.ref.current = { contentWindow: iframeWin };
    bridgeCleanup = effects[1].fn();

    msgListeners[0]({
      source: iframeWin,
      origin: "null",
      data: { jsonrpc: "2.0", id: "init-with-remote", method: "ui/initialize", params: {} },
    });
    await new Promise((r) => setTimeout(r, 0));
    const initResp2 = posted.find((m) => m.id === "init-with-remote");
    assert.deepEqual(initResp2.result.hostCapabilities.message, { text: {} });

    // Dispose remote service -> cached remoteSession ref must clear!
    assert.equal(typeof remoteCleanup, "function");
    remoteCleanup();
    msgListeners[0]({
      source: iframeWin,
      origin: "null",
      data: { jsonrpc: "2.0", id: "init-after-dispose", method: "ui/initialize", params: {} },
    });
    await new Promise((r) => setTimeout(r, 0));
    const initResp3 = posted.find((m) => m.id === "init-after-dispose");
    assert.equal("message" in initResp3.result.hostCapabilities, false);
    disposePresent();
  } finally {
    if (typeof bridgeCleanup === "function") bridgeCleanup();
    if (prevWindow === undefined) delete globalThis.window;
    else globalThis.window = prevWindow;
    if (prevDocument === undefined) delete globalThis.document;
    else globalThis.document = prevDocument;
  }
});

test("client bridge ui/initialize resets initialized state and clears stale queue; pre-init queue coalesces by method preserving essay_id", async () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { createRpcBridge } = plugin._internals;

  /** @type {any[]} */
  const posted = [];
  const iframeWin = { postMessage(data) { posted.push(data); } };
  let theme = "light";
  /** @type {Array<{ id: number, fn: () => void, cleared: boolean }>} */
  const timers = [];

  const bridge = createRpcBridge({
    ctx: { inject() {} },
    getIframeWindow: () => iframeWin,
    getSessionId: () => "s1",
    getTheme: () => /** @type {"dark" | "light"} */ (theme),
    setTimeoutFn(fn) {
      const entry = { id: timers.length + 1, fn, cleared: false };
      timers.push(entry);
      return /** @type {any} */ (entry.id);
    },
    clearTimeoutFn(id) {
      const match = timers.find((t) => t.id === id);
      if (match) {
        match.cleared = true;
      }
    },
  });

  // Queue multiple notifications before ui/notifications/initialized:
  // 1. Two theme changes -> coalesced to latest ("dark").
  bridge.notifyHostContextChanged();
  theme = "dark";
  bridge.notifyHostContextChanged();

  // 2. Tool refresh with essay_id followed by null-essay visibility refresh -> coalesced preserving essay_id!
  bridge.scheduleToolResultRefresh("MOD4001");
  timers[timers.length - 1].fn();
  bridge.scheduleToolResultRefresh(null);
  timers[timers.length - 1].fn();

  assert.equal(posted.length, 0, "must not post before ui/notifications/initialized");

  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", method: "ui/notifications/initialized" },
  });
  assert.equal(bridge.isInitialized(), true);
  assert.equal(posted.length, 2, "must coalesce duplicate methods before flush");
  assert.equal(posted[0].method, "ui/notifications/host-context-changed");
  assert.equal(posted[0].params.theme, "dark");
  assert.deepEqual(posted[1], {
    jsonrpc: "2.0",
    method: "ui/notifications/tool-result",
    params: { content: [], structuredContent: { essay_id: "MOD4001" } },
  });

  // Now simulate iframe reload while a debounce refresh timer is armed:
  // ui/initialize must reset initialized=false, clear queued notifications, AND cancel the armed timer!
  posted.length = 0;
  bridge.scheduleToolResultRefresh("MOD-STALE");
  const armedTimer = timers[timers.length - 1];
  assert.equal(armedTimer.cleared, false);
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", id: "reinit-1", method: "ui/initialize", params: {} },
  });
  assert.equal(bridge.isInitialized(), false);
  assert.equal(armedTimer.cleared, true, "ui/initialize must clear armed debounce timer from prior generation");

  // Queue a stale notification before second re-initialize; second ui/initialize must clear it!
  bridge.notifyHostContextChanged();
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", id: "reinit-2", method: "ui/initialize", params: {} },
  });
  posted.length = 0;
  await bridge.handleMessageEvent({
    source: iframeWin,
    origin: "null",
    data: { jsonrpc: "2.0", method: "ui/notifications/initialized" },
  });
  assert.equal(posted.length, 0, "stale queue from previous iframe generation must be cleared on ui/initialize");

  bridge.dispose();
});

test("extractValidatedEssayId prioritizes parsed object fields over argsRaw and guards malformed/oversized/traversal argsRaw", () => {
  const plugin = clientModule.createEssayWriterClientPlugin(() => ({}));
  const { extractValidatedEssayId } = plugin._internals;

  // 1. Parsed object fields take precedence over argsRaw (even when argsRaw is invalid/different).
  assert.equal(
    extractValidatedEssayId({
      structuredContent: { essay_id: "MOD-STRUCT" },
      argsRaw: JSON.stringify({ essay_id: "MOD-RAW" }),
    }),
    "MOD-STRUCT",
  );
  assert.equal(
    extractValidatedEssayId({
      arguments: { essay_id: "MOD-ARGS" },
      argsRaw: "{not-json",
    }),
    "MOD-ARGS",
  );
  assert.equal(
    extractValidatedEssayId({
      args: { essay_id: "MOD-SHORT" },
      argsRaw: JSON.stringify({ essay_id: "MOD-RAW" }),
    }),
    "MOD-SHORT",
  );
  assert.equal(
    extractValidatedEssayId({
      input: { essay_id: "MOD-INPUT" },
      argsRaw: JSON.stringify({ essay_id: "MOD-RAW" }),
    }),
    "MOD-INPUT",
  );

  // 2. Malformed JSON, oversized (>262144 chars), missing essay_id, and traversal argsRaw return null.
  assert.equal(extractValidatedEssayId({ argsRaw: "{broken json" }), null);
  assert.equal(
    extractValidatedEssayId({ argsRaw: JSON.stringify({ essay_id: "../escape" }) }),
    null,
  );
  assert.equal(
    extractValidatedEssayId({ argsRaw: JSON.stringify({ action: "list" }) }),
    null,
  );
  const oversized = `{"essay_id":"MOD1001","pad":"${"x".repeat(262_145)}"}`;
  assert.equal(extractValidatedEssayId({ argsRaw: oversized }), null);
});
