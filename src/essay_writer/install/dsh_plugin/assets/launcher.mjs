// @ts-check
/**
 * Zero-dependency verified Node.js launcher for the `dsh-essay-writer` npm plugin.
 *
 * Bootstraps an isolated, hash-pinned Python 3.12+ virtual environment under
 * `~/.essay-writer/dsh-runtime/v<version>/` on first launch and hands off stdio
 * directly to `python -P -m essay_writer [...args]`. Never writes to stdout
 * before the verified MCP server spawns.
 */

import { spawn } from "node:child_process";
import { createHash, randomBytes } from "node:crypto";
import { constants as fsConstants, realpathSync } from "node:fs";
import {
  access,
  chmod,
  lstat,
  mkdir,
  open,
  readdir,
  readFile,
  realpath,
  rename,
  rm,
  stat,
  unlink,
} from "node:fs/promises";
import { homedir, tmpdir } from "node:os";
import { dirname, isAbsolute, join, normalize, resolve, win32 as win32Path } from "node:path";
import { fileURLToPath } from "node:url";

export const REPO = "4zhmv6zvj2-afk/essay-writer";
export const GITHUB_DOWNLOAD_PREFIX = `/${REPO}/releases/download/`;
export const GITHUB_DOWNLOAD_URL_PREFIX = `https://github.com${GITHUB_DOWNLOAD_PREFIX}`;
export const ALLOWED_WHEEL_HOSTS = Object.freeze(
  new Set([
    "github.com",
    "release-assets.githubusercontent.com",
    "objects.githubusercontent.com",
  ]),
);
export const MAX_WHEEL_BYTES = 32 * 1024 * 1024;
export const MAX_UV_BYTES = 64 * 1024 * 1024;
export const UV_VERSION = "0.13.7";
export const UV_MIN_VERSION = "0.13.0";
export const UV_DOWNLOAD_PREFIX = "/astral-sh/uv/releases/download/";
export const UV_DOWNLOAD_URL_PREFIX = `https://github.com${UV_DOWNLOAD_PREFIX}`;
/**
 * Hash-pinned `uv` release archive manifest (kept byte-for-byte in sync with
 * `bootstrap.sh` and `bootstrap.ps1`).
 */
export const UV_RELEASES = Object.freeze({
  "darwin/arm64": Object.freeze({
    filename: "uv-aarch64-apple-darwin.tar.gz",
    sha256: "81b811b57e4624df7ed3aac148e0359100d9962f3d9dce00aec533dc2e086731",
  }),
  "linux/x64": Object.freeze({
    filename: "uv-x86_64-unknown-linux-gnu.tar.gz",
    sha256: "c5221ff41b7892bfc223543883600125f6a47fe845093e0f5bdff4f359196d83",
  }),
  "linux/arm64": Object.freeze({
    filename: "uv-aarch64-unknown-linux-gnu.tar.gz",
    sha256: "71279f8d3c67241e807b9d8db872d1bf541579fb9f08b7d1eb1682196d1e57dc",
  }),
  "win32/x64": Object.freeze({
    filename: "uv-x86_64-pc-windows-msvc.zip",
    sha256: "0cdc5b38fe5a8168ed6a25814f5ba43c21d313dd3187314fccb37b7cec46e021",
  }),
  "win32/arm64": Object.freeze({
    filename: "uv-aarch64-pc-windows-msvc.zip",
    sha256: "505d9e65e7692bac3ddf98c66754aa26c5050c409c184af30a881a0a72cc85e3",
  }),
});
export const SANITY_IMPORT_CODE =
  "import cryptography.hazmat.bindings._rust, lxml.etree, pydantic_core, pypdfium2, rpds, essay_writer, essay_writer.mcp.server_vnext";
export const CAMP_CITE_PREFETCH_CODE =
  "import json; from essay_writer.install.camp_cite_bin import ensure_camp_cite_cli; print(json.dumps(ensure_camp_cite_cli()))";
export const CAMP_CITE_PREFETCH_TIMEOUT_MS = 60_000;
export const DOWNLOAD_TIMEOUT_MS = 120_000;
export const MAX_REDIRECTS = 3;
export const LOCK_STALE_MS = 15 * 60 * 1000;
export const LOCK_INIT_GRACE_MS = 5_000;
export const LOCK_CORRUPT_STALE_MS = 10_000;
export const LOCK_WAIT_TIMEOUT_MS = 170_000;
export const LOCK_POLL_INTERVAL_MS = 150;
export const INSTALL_ERROR_TTL_MS = 30_000;
export const PYTHON_PROBE_TIMEOUT_MS = 5_000;
export const SANITY_IMPORT_TIMEOUT_MS = 30_000;
export const PIP_TIMEOUT_MS = 300_000;
export const MIN_PYTHON_MINOR = 12;
export const DEFAULT_RUNTIME_DIR_SEGMENTS = Object.freeze([".essay-writer", "dsh-runtime"]);

const VERSION_RE = /^\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.]+)?$/;
const WHEEL_FILENAME_RE = /^essay_writer-[0-9A-Za-z._-]+-py3-none-any\.whl$/;
const SHA256_RE = /^[0-9a-f]{64}$/;
const RUNTIME_VERSION_DIR_RE =
  /^v\d+\.\d+\.\d+(?:[-+][A-Za-z0-9.]+)?(?:-(?:darwin|linux|win32)-(?:arm64|x64|ia32|arm))?$/;
const STAGING_DIR_RE = /^\.(?:uv-)?staging-(\d+)-[0-9a-f]+$/;
// eslint-disable-next-line no-control-regex
const CONTROL_CHAR_RE = /[\x00-\x1f\x7f\u0080-\u009f]/;

const BOOTSTRAP_SCRUB_ENV_KEYS = Object.freeze(
  new Set([
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "PYTHONINSPECT",
    "PYTHONUSERBASE",
    "PIP_CONFIG_FILE",
    "ELECTRON_RUN_AS_NODE",
    "OPENALEX_API_KEY",
    "CONSENSUS_API_KEY",
    "XAI_API_KEY",
    "ESSAY_WRITER_UNPAYWALL_EMAIL",
    "GEMINI_API_KEY",
    "TYPESAFE_API_KEY",
    "OPENROUTER_API_KEY",
  ]),
);

const LAUNCH_SCRUB_ENV_KEYS = Object.freeze(
  new Set([
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "ELECTRON_RUN_AS_NODE",
    "PYTHONINSPECT",
  ]),
);

const POSIX_STOP_WALK_ROOTS = Object.freeze(
  new Set(["/", "/tmp", "/private/tmp", "/var/tmp", "/private/var/tmp"]),
);

const O_NOFOLLOW = typeof fsConstants.O_NOFOLLOW === "number" ? fsConstants.O_NOFOLLOW : 0;

/**
 * @typedef {{
 *   version: string,
 *   wheel_filename: string,
 *   wheel_sha256: string,
 *   wheel_url: string,
 * }} RuntimeManifest
 */

const PYTHON_PROBE_RE = /^cpython-3\.(1[2-5])\b/;
const MAX_MANAGED_PYTHON_SCAN = 64;
const UV_VERSION_RE = /\buv\s+(\d+)\.(\d+)\.(\d+)/i;

/**
 * @typedef {"dsh" | "system" | "managed"} PythonSource
 */

/**
 * @typedef {{
 *   command: string,
 *   prefixArgs: string[],
 *   source: PythonSource,
 * }} PythonCandidate
 */

/**
 * @typedef {{
 *   command: string,
 *   prefixArgs: string[],
 *   executable: string,
 *   version: [number, number, number],
 *   source: PythonSource,
 * }} SuitablePython
 */

/**
 * @typedef {{
 *   blocked: boolean,
 *   reason: string,
 * }} CodesignCheckResult
 */

/**
 * @typedef {(
 *   executablePath: string,
 *   options?: {
 *     platform?: string,
 *     cwd?: string,
 *     env?: Record<string, string>,
 *     spawnImpl?: typeof spawn,
 *     timeoutMs?: number,
 *   }
 * ) => Promise<CodesignCheckResult>} CodesignCheckFn
 */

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
 * @param {unknown} err
 * @returns {string}
 */
function errorCode(err) {
  if (err && typeof err === "object" && "code" in err && typeof err.code === "string") {
    return err.code;
  }
  return "";
}

/**
 * @param {unknown} err
 * @returns {string}
 */
function errorMessage(err) {
  if (err instanceof Error) {
    return err.message;
  }
  return String(err);
}

/**
 * Strict CLI argv allowlist: ONLY `[]` or `["--reviewer"]`.
 *
 * @param {readonly string[]} argv
 * @returns {string[]}
 */
export function parseLauncherArgs(argv) {
  if (!Array.isArray(argv)) {
    throw new Error("Launcher arguments must be an array.");
  }
  if (argv.length === 0) {
    return [];
  }
  if (argv.length === 1 && argv[0] === "--reviewer") {
    return ["--reviewer"];
  }
  throw new Error(
    `Unsupported launcher arguments: ${JSON.stringify(argv)}. Only no arguments or "--reviewer" are permitted.`,
  );
}

/**
 * Fail fast on platforms where prebuilt binary wheels for `requirements-runtime.txt`
 * (`cryptography`) are unavailable.
 *
 * @param {string} [platform]
 * @param {string} [arch]
 */
export function checkSupportedPlatform(platform = process.platform, arch = process.arch) {
  if (platform === "darwin" && arch === "x64") {
    throw new Error(
      "Unsupported platform darwin/x64 (Intel Mac): Intel Macs are not supported. " +
        "Use Apple Silicon (darwin/arm64).",
    );
  }
  if (platform === "win32" && arch === "ia32") {
    throw new Error(
      "Unsupported platform win32/ia32 (32-bit Windows): prebuilt binary wheels for pinned " +
        "runtime dependencies (cryptography) are unavailable. Use 64-bit Windows (win32/x64 or arm64).",
    );
  }
}

/**
 * Validate a GitHub release or redirect asset URL with I16 parity (`update.py:_checked_asset_url`):
 * HTTPS only, port 443 only, no userinfo, no control chars, strict GitHub host allowlist,
 * and path prefix + traversal checks on `github.com`.
 *
 * @param {unknown} rawUrl
 * @param {{ allowedPathPrefix?: string, label?: string }} [options]
 * @returns {string}
 */
export function validateGithubReleaseUrl(rawUrl, options = {}) {
  const allowedPathPrefix = options.allowedPathPrefix ?? GITHUB_DOWNLOAD_PREFIX;
  const label = options.label ?? "Release asset";
  if (typeof rawUrl !== "string" || !rawUrl || rawUrl !== rawUrl.trim() || CONTROL_CHAR_RE.test(rawUrl)) {
    throw new Error(`${label} URL is invalid or contains control characters.`);
  }
  /** @type {URL} */
  let parsed;
  try {
    parsed = new URL(rawUrl);
  } catch {
    throw new Error(`${label} URL could not be parsed.`);
  }
  if (parsed.protocol !== "https:") {
    throw new Error(`${label} URL must use https: (got ${parsed.protocol}).`);
  }
  if (parsed.username !== "" || parsed.password !== "") {
    throw new Error(`${label} URL must not contain userinfo.`);
  }
  // Guard against raw `@` in authority segment before path/query/hash.
  const schemeEnd = rawUrl.indexOf("://");
  const authorityAndRest = schemeEnd >= 0 ? rawUrl.slice(schemeEnd + 3) : "";
  const firstDelimiter = authorityAndRest.search(/[/?#]/);
  const rawAuthority = firstDelimiter >= 0 ? authorityAndRest.slice(0, firstDelimiter) : authorityAndRest;
  if (rawAuthority.includes("@")) {
    throw new Error(`${label} URL must not contain userinfo.`);
  }
  if (parsed.port !== "" && parsed.port !== "443") {
    throw new Error(`${label} URL must use port 443 (got ${parsed.port}).`);
  }
  const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  if (!host || !ALLOWED_WHEEL_HOSTS.has(host)) {
    throw new Error(`${label} host is not allowed: ${host || "missing host"}.`);
  }
  if (host === "github.com") {
    const rawPath = parsed.pathname;
    /** @type {string} */
    let decodedPath;
    try {
      decodedPath = decodeURIComponent(rawPath);
    } catch {
      throw new Error(`${label} URL contains malformed percent-encoding.`);
    }
    for (const candidate of [rawPath, decodedPath]) {
      if (
        !candidate.startsWith(allowedPathPrefix) ||
        candidate.includes("\\") ||
        candidate.includes("\x00") ||
        CONTROL_CHAR_RE.test(candidate) ||
        candidate.split("/").includes("..")
      ) {
        throw new Error(`${label} path is not allowed on github.com.`);
      }
    }
  }
  return parsed.href;
}

/**
 * Validate a release wheel or redirect URL pinned strictly to this repository's releases.
 *
 * @param {unknown} rawUrl
 * @returns {string}
 */
export function validateWheelAssetUrl(rawUrl) {
  return validateGithubReleaseUrl(rawUrl, {
    allowedPathPrefix: GITHUB_DOWNLOAD_PREFIX,
    label: "Release asset",
  });
}

/**
 * Validate a pinned `uv` release archive or redirect URL (`astral-sh/uv` version `UV_VERSION` only).
 *
 * @param {unknown} rawUrl
 * @returns {string}
 */
export function validateUvAssetUrl(rawUrl) {
  return validateGithubReleaseUrl(rawUrl, {
    allowedPathPrefix: `${UV_DOWNLOAD_PREFIX}${UV_VERSION}/`,
    label: "uv release asset",
  });
}

/**
 * Strictly validate `runtime-manifest.json` before any disk or network access.
 *
 * @param {unknown} raw
 * @returns {RuntimeManifest}
 */
export function validateRuntimeManifest(raw) {
  if (!isPlainObject(raw)) {
    throw new Error("runtime-manifest.json must be a JSON object.");
  }
  const version = raw.version;
  if (typeof version !== "string" || !VERSION_RE.test(version) || version.includes("..")) {
    throw new Error("runtime-manifest.json has an invalid version.");
  }
  const wheelFilename = raw.wheel_filename;
  if (
    typeof wheelFilename !== "string" ||
    !WHEEL_FILENAME_RE.test(wheelFilename) ||
    wheelFilename.includes("..")
  ) {
    throw new Error("runtime-manifest.json has an invalid wheel_filename.");
  }
  const wheelSha256 = raw.wheel_sha256;
  if (typeof wheelSha256 !== "string" || !SHA256_RE.test(wheelSha256)) {
    throw new Error("runtime-manifest.json has an invalid wheel_sha256.");
  }
  const wheelUrlRaw = raw.wheel_url;
  if (typeof wheelUrlRaw !== "string") {
    throw new Error("runtime-manifest.json has an invalid wheel_url.");
  }
  const validatedHref = validateWheelAssetUrl(wheelUrlRaw);
  const parsedUrl = new URL(validatedHref);
  if (
    parsedUrl.search !== "" ||
    parsedUrl.hash !== "" ||
    !wheelUrlRaw.startsWith(GITHUB_DOWNLOAD_URL_PREFIX) ||
    !wheelUrlRaw.endsWith(`/${wheelFilename}`) ||
    !parsedUrl.pathname.endsWith(`/${wheelFilename}`)
  ) {
    throw new Error(
      "runtime-manifest.json wheel_url must target the pinned GitHub releases download path ending with wheel_filename.",
    );
  }
  return {
    version,
    wheel_filename: wheelFilename,
    wheel_sha256: wheelSha256,
    wheel_url: validatedHref,
  };
}

/**
 * Validate a single directory/file segment name (no traversal, separators, or control chars).
 *
 * @param {string} segment
 */
function assertSafeSegment(segment) {
  if (
    typeof segment !== "string" ||
    !segment ||
    segment === "." ||
    segment === ".." ||
    segment.includes("/") ||
    segment.includes("\\") ||
    segment.includes(":") ||
    CONTROL_CHAR_RE.test(segment)
  ) {
    throw new Error(`Unsafe runtime path segment: ${JSON.stringify(segment)}`);
  }
}

/**
 * Validate `runtimeDirSegments`: non-empty array of plain relative single-segment strings.
 * Defaults to `[".essay-writer", "dsh-runtime"]` when omitted.
 *
 * @param {readonly string[] | undefined} rawSegments
 * @returns {readonly string[]}
 */
function resolveRuntimeDirSegments(rawSegments) {
  if (rawSegments === undefined) {
    return DEFAULT_RUNTIME_DIR_SEGMENTS;
  }
  if (!Array.isArray(rawSegments) || rawSegments.length === 0) {
    throw new Error("runtimeDirSegments must be a non-empty array of relative path segments.");
  }
  /** @type {string[]} */
  const validated = [];
  for (const segment of rawSegments) {
    if (
      typeof segment !== "string" ||
      !segment ||
      segment !== segment.trim() ||
      segment === "." ||
      segment === ".." ||
      segment.includes("/") ||
      segment.includes("\\") ||
      segment.includes(":") ||
      CONTROL_CHAR_RE.test(segment)
    ) {
      throw new Error(`Unsafe runtimeDirSegments entry: ${JSON.stringify(segment)}`);
    }
    validated.push(segment);
  }
  return validated;
}

/**
 * Validate a runtime version directory name (`v<semver>` or `v<semver>-<platform>-<arch>`).
 *
 * @param {unknown} rawVersionDirName
 * @returns {string}
 */
function assertValidVersionDirName(rawVersionDirName) {
  if (
    typeof rawVersionDirName !== "string" ||
    !rawVersionDirName ||
    rawVersionDirName === "." ||
    rawVersionDirName === ".." ||
    rawVersionDirName.includes("/") ||
    rawVersionDirName.includes("\\") ||
    rawVersionDirName.includes(":") ||
    rawVersionDirName.includes("..") ||
    CONTROL_CHAR_RE.test(rawVersionDirName) ||
    !RUNTIME_VERSION_DIR_RE.test(rawVersionDirName)
  ) {
    throw new Error(`Invalid runtime versionDirName: ${JSON.stringify(rawVersionDirName)}`);
  }
  return rawVersionDirName;
}

/**
 * Validate optional `preserveDirNames` iterable of safe single-segment strings.
 *
 * @param {Iterable<string> | undefined} rawPreserveDirNames
 * @returns {string[] | undefined}
 */
function resolvePreserveDirNames(rawPreserveDirNames) {
  if (rawPreserveDirNames === undefined) {
    return undefined;
  }
  if (
    typeof rawPreserveDirNames === "string" ||
    rawPreserveDirNames === null ||
    typeof rawPreserveDirNames !== "object" ||
    typeof rawPreserveDirNames[Symbol.iterator] !== "function"
  ) {
    throw new Error("preserveDirNames must be an iterable of safe directory names.");
  }
  /** @type {string[]} */
  const validated = [];
  for (const entry of rawPreserveDirNames) {
    assertSafeSegment(entry);
    validated.push(entry);
  }
  return validated;
}

/**
 * Walk each component under `homeDir` with `lstat`, refusing symlinks and Windows NTFS junctions
 * (`isSymbolicLink()`), without walking ancestors above `homeDir` (avoids false positives on
 * macOS `/var` -> `/private/var` and Windows 8.3 short paths). On POSIX, verifies ownership and
 * rejects group/world-writable directories.
 *
 * @param {string} homeDir
 * @param {readonly string[]} segments
 * @param {{ create?: boolean, platform?: string, getuid?: (() => number) | undefined }} [options]
 * @returns {Promise<string>}
 */
export async function ensureConfinedDir(homeDir, segments, options = {}) {
  const create = options.create !== false;
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;

  if (typeof homeDir !== "string" || !homeDir || CONTROL_CHAR_RE.test(homeDir)) {
    throw new Error("Home directory path is invalid.");
  }

  let homeSt;
  try {
    homeSt = await lstat(homeDir);
  } catch (err) {
    throw new Error(`Home directory is unavailable: ${errorMessage(err)}`);
  }
  if (homeSt.isSymbolicLink() || !homeSt.isDirectory()) {
    throw new Error("Home directory must be a real directory, not a symbolic link.");
  }

  let current = homeDir;
  for (const segment of segments) {
    assertSafeSegment(segment);
    current = join(current, segment);
    /** @type {DshFsStats | null} */
    let st = null;
    try {
      st = await lstat(current);
    } catch (err) {
      if (errorCode(err) !== "ENOENT") {
        throw err;
      }
      if (!create) {
        throw new Error(`Runtime directory does not exist: ${segment}`);
      }
      try {
        await mkdir(current, { mode: 0o700 });
      } catch (mkdirErr) {
        if (errorCode(mkdirErr) !== "EEXIST") {
          throw mkdirErr;
        }
      }
      st = await lstat(current);
    }
    if (st.isSymbolicLink()) {
      throw new Error(`Refusing symbolic link or junction in runtime path: ${segment}`);
    }
    if (!st.isDirectory()) {
      throw new Error(`Expected directory in runtime path, found non-directory: ${segment}`);
    }
    if (platform !== "win32") {
      if (typeof getuid === "function" && st.uid !== getuid()) {
        throw new Error(`Refusing runtime directory not owned by current user: ${segment}`);
      }
      if ((st.mode & 0o022) !== 0) {
        throw new Error(`Refusing group- or world-writable runtime directory: ${segment}`);
      }
    }
  }
  return current;
}

/**
 * Verify a file path is a regular non-symlink file with safe POSIX ownership/mode.
 *
 * @param {string} filePath
 * @param {{ platform?: string, getuid?: (() => number) | undefined }} [options]
 * @returns {Promise<DshFsStats | null>}
 */
export async function statConfinedFile(filePath, options = {}) {
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  /** @type {DshFsStats} */
  let st;
  try {
    st = await lstat(filePath);
  } catch (err) {
    if (errorCode(err) === "ENOENT") {
      return null;
    }
    throw err;
  }
  if (st.isSymbolicLink()) {
    throw new Error(`Refusing symbolic link in runtime directory: ${filePath}`);
  }
  if (!st.isFile()) {
    throw new Error(`Expected regular file in runtime directory: ${filePath}`);
  }
  if (platform !== "win32") {
    if (typeof getuid === "function" && st.uid !== getuid()) {
      throw new Error(`Refusing runtime file not owned by current user: ${filePath}`);
    }
    if ((st.mode & 0o022) !== 0) {
      throw new Error(`Refusing group- or world-writable runtime file: ${filePath}`);
    }
  }
  return st;
}

/**
 * Write a file atomically with mode `0o600` (temp `O_CREAT|O_EXCL` + rename).
 *
 * @param {string} dirPath
 * @param {string} filename
 * @param {string} content
 * @param {string} [platform]
 */
async function writePrivateAtomic(dirPath, filename, content, platform = process.platform) {
  assertSafeSegment(filename);
  const targetPath = join(dirPath, filename);
  // Refuse if target already exists as a symlink.
  try {
    const existing = await lstat(targetPath);
    if (existing.isSymbolicLink()) {
      throw new Error(`Refusing to overwrite symbolic link: ${filename}`);
    }
  } catch (err) {
    if (errorCode(err) !== "ENOENT") {
      throw err;
    }
  }
  const tmpName = `.${filename}.tmp-${process.pid}-${randomBytes(6).toString("hex")}`;
  const tmpPath = join(dirPath, tmpName);
  const flags =
    fsConstants.O_CREAT | fsConstants.O_EXCL | fsConstants.O_WRONLY | O_NOFOLLOW;
  const handle = await open(tmpPath, flags, 0o600);
  try {
    if (platform !== "win32") {
      await handle.chmod(0o600);
    }
    await handle.writeFile(content, { encoding: "utf8" });
  } catch (err) {
    await handle.close().catch(() => {});
    await unlink(tmpPath).catch(() => {});
    throw err;
  }
  await handle.close();
  try {
    await rename(tmpPath, targetPath);
  } catch (err) {
    await unlink(tmpPath).catch(() => {});
    throw err;
  }
}

/**
 * Append a line to the private `0o600` bootstrap log under `runtimeRoot`.
 * Never writes to stdout.
 *
 * @param {string} runtimeRoot
 * @param {string} message
 * @param {{ platform?: string, getuid?: (() => number) | undefined, stderrWrite?: (s: string) => void }} [options]
 */
async function logBootstrap(runtimeRoot, message, options = {}) {
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  const stderrWrite = options.stderrWrite || ((s) => {
    process.stderr.write(s);
  });
  const line = `[dsh-essay-writer] ${message}\n`;
  stderrWrite(line);

  const logPath = join(runtimeRoot, "bootstrap.log");
  try {
    const existing = await statConfinedFile(logPath, { platform, getuid });
    if (existing && platform !== "win32" && (existing.mode & 0o077) !== 0) {
      await chmod(logPath, 0o600);
    }
    const flags = fsConstants.O_CREAT | fsConstants.O_APPEND | fsConstants.O_WRONLY | O_NOFOLLOW;
    const handle = await open(logPath, flags, 0o600);
    try {
      const fstat = await handle.stat();
      if (!fstat.isFile()) {
        return;
      }
      if (platform !== "win32" && (fstat.mode & 0o077) !== 0) {
        await handle.chmod(0o600);
      }
      await handle.writeFile(`${new Date().toISOString()} ${message}\n`, { encoding: "utf8" });
    } finally {
      await handle.close();
    }
  } catch {
    // Logging failure must not mask the underlying bootstrap action, except symlink errors already caught above.
  }
}

/**
 * Build scrubbed environment for bootstrap subprocesses (`venv`, `pip`, Python probes).
 * Strips ambient Python overrides, Electron shim flag, and API keys while preserving
 * proxy/CA settings.
 *
 * @param {Record<string, string | undefined>} [baseEnv]
 * @param {string} [platform]
 * @returns {Record<string, string>}
 */
export function buildBootstrapEnv(baseEnv = process.env, platform = process.platform) {
  /** @type {Record<string, string>} */
  const out = {};
  for (const [k, v] of Object.entries(baseEnv)) {
    if (typeof v !== "string") {
      continue;
    }
    const upper = k.toUpperCase();
    if (
      BOOTSTRAP_SCRUB_ENV_KEYS.has(k) ||
      BOOTSTRAP_SCRUB_ENV_KEYS.has(upper) ||
      upper.startsWith("UV_")
    ) {
      continue;
    }
    out[k] = v;
  }
  out.PIP_DISABLE_PIP_VERSION_CHECK = "1";
  out.PIP_NO_INPUT = "1";
  out.PYTHONUTF8 = "1";
  out.PYTHONSAFEPATH = "1";
  out.PYTHONNOUSERSITE = "1";
  if (platform === "win32") {
    out.NoDefaultCurrentDirectoryInExePath = "1";
  }
  return out;
}

/**
 * Build child environment for launching the verified MCP server.
 *
 * @param {Record<string, string | undefined>} [baseEnv]
 * @returns {Record<string, string>}
 */
export function buildLaunchEnv(baseEnv = process.env) {
  /** @type {Record<string, string>} */
  const out = {};
  for (const [k, v] of Object.entries(baseEnv)) {
    if (typeof v !== "string") {
      continue;
    }
    const upper = k.toUpperCase();
    if (LAUNCH_SCRUB_ENV_KEYS.has(k) || LAUNCH_SCRUB_ENV_KEYS.has(upper)) {
      continue;
    }
    out[k] = v;
  }
  out.PYTHONUTF8 = "1";
  out.PYTHONSAFEPATH = "1";
  return out;
}

/**
 * Check whether a PID is currently alive.
 * `ESRCH` -> dead (`false`); `EPERM` or success -> alive (`true`).
 *
 * @param {number} pid
 * @param {(pid: number, signal?: number | string) => boolean} [killFn]
 * @returns {boolean}
 */
export function isPidAlive(pid, killFn = process.kill) {
  if (!Number.isInteger(pid) || pid <= 0) {
    return false;
  }
  try {
    killFn(pid, 0);
    return true;
  } catch (err) {
    const code = errorCode(err);
    if (code === "EPERM") {
      return true;
    }
    if (code === "ESRCH") {
      return false;
    }
    return false;
  }
}

/**
 * Compute path to the virtual environment's Python executable.
 *
 * @param {string} venvDir
 * @param {string} [platform]
 * @returns {string}
 */
export function getVenvPythonPath(venvDir, platform = process.platform) {
  return platform === "win32"
    ? join(venvDir, "Scripts", "python.exe")
    : join(venvDir, "bin", "python");
}

/**
 * Compute SHA-256 hex digest of a UTF-8 string or byte buffer.
 *
 * @param {Uint8Array | string} data
 * @returns {string}
 */
export function sha256Hex(data) {
  return createHash("sha256").update(data).digest("hex");
}

/**
 * Write a short-lived `.install-error.json` (TTL 30s) so a sibling waiter
 * (e.g. `essay_reviewer`) fails fast with the same clear error.
 *
 * @param {string} runtimeRoot
 * @param {{
 *   message: string,
 *   failedAtMs: number,
 *   version: string,
 *   wheel_sha256: string,
 *   requirements_sha256: string,
 * }} payload
 * @param {string} [platform]
 */
export async function writeInstallError(runtimeRoot, payload, platform = process.platform) {
  await writePrivateAtomic(runtimeRoot, ".install-error.json", JSON.stringify(payload, null, 2) + "\n", platform);
}

/**
 * Read a fresh `.install-error.json` matching the current manifest/requirements.
 *
 * @param {string} runtimeRoot
 * @param {{ version: string, wheel_sha256: string, requirements_sha256: string }} expected
 * @param {{
 *   nowFn?: () => number,
 *   ttlMs?: number,
 *   platform?: string,
 *   getuid?: (() => number) | undefined,
 * }} [options]
 * @returns {Promise<string | null>}
 */
export async function readFreshInstallError(runtimeRoot, expected, options = {}) {
  const nowFn = options.nowFn || (() => Date.now());
  const ttlMs = options.ttlMs ?? INSTALL_ERROR_TTL_MS;
  const errPath = join(runtimeRoot, ".install-error.json");
  let st;
  try {
    st = await statConfinedFile(errPath, { platform: options.platform, getuid: options.getuid });
  } catch {
    return null;
  }
  if (!st) {
    return null;
  }
  try {
    const text = await readFile(errPath, "utf8");
    const parsed = JSON.parse(text);
    if (!isPlainObject(parsed)) {
      return null;
    }
    const failedAtMs = typeof parsed.failedAtMs === "number" ? parsed.failedAtMs : 0;
    if (
      typeof parsed.message === "string" &&
      parsed.message.trim() &&
      parsed.version === expected.version &&
      parsed.wheel_sha256 === expected.wheel_sha256 &&
      parsed.requirements_sha256 === expected.requirements_sha256 &&
      nowFn() - failedAtMs >= 0 &&
      nowFn() - failedAtMs < ttlMs
    ) {
      return parsed.message.trim();
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * @typedef {
 *   | { kind: "json", nonce: string, ino: number, mtimeMs: number }
 *   | { kind: "corrupt", ino: number, mtimeMs: number }
 * } StaleLockSnapshot
 */

/**
 * Break a stale `.install.lock` atomically behind an exclusive `.install.lock.recover`
 * guard so concurrent contenders can never both break a dead lock and both acquire it.
 *
 * Re-verifies that `.install.lock` still matches `expectedSnapshot` inside the recovery
 * lock before renaming aside and unlinking. Treats Windows transient `EBUSY`/`EPERM` on
 * rename as retryable.
 *
 * @param {string} runtimeRoot
 * @param {string} lockPath
 * @param {StaleLockSnapshot} expectedSnapshot
 * @param {{
 *   nowFn: () => number,
 *   killFn: (pid: number, signal?: number | string) => boolean,
 *   pid: number,
 *   platform: string,
 *   getuid: (() => number) | undefined,
 *   recoverStaleMs: number,
 * }} options
 * @returns {Promise<boolean>}
 */
async function breakStaleLock(runtimeRoot, lockPath, expectedSnapshot, options) {
  const recoverPath = `${lockPath}.recover`;
  const recoverNonce = randomBytes(12).toString("hex");
  const flags = fsConstants.O_CREAT | fsConstants.O_EXCL | fsConstants.O_WRONLY | O_NOFOLLOW;

  /** @type {DshFileHandle | null} */
  let recoverHandle = null;
  try {
    recoverHandle = await open(recoverPath, flags, 0o600);
    if (options.platform !== "win32") {
      await recoverHandle.chmod(0o600);
    }
    await recoverHandle.writeFile(
      JSON.stringify({ pid: options.pid, startedAtMs: options.nowFn(), nonce: recoverNonce }) + "\n",
      { encoding: "utf8" },
    );
    await recoverHandle.close();
    recoverHandle = null;
  } catch (err) {
    if (recoverHandle) {
      await recoverHandle.close().catch(() => {});
      await unlink(recoverPath).catch(() => {});
    }
    if (errorCode(err) !== "EEXIST") {
      if (options.platform === "win32" && (errorCode(err) === "EBUSY" || errorCode(err) === "EPERM")) {
        return false;
      }
      throw err;
    }
    // Check whether an earlier recovery process crashed and left a stale `.recover` lock.
    try {
      const recSt = await lstat(recoverPath);
      if (recSt.isSymbolicLink() || !recSt.isFile()) {
        throw new Error("Refusing non-regular or symbolic link .install.lock.recover file.");
      }
      const recRaw = await readFile(recoverPath, "utf8");
      const now = options.nowFn();
      let recStale = false;
      if (!recRaw.trim()) {
        recStale = Math.max(0, now - recSt.mtimeMs) >= options.recoverStaleMs;
      } else {
        /** @type {unknown} */
        let recParsed = null;
        try {
          recParsed = JSON.parse(recRaw);
        } catch {
          recParsed = null;
        }
        if (!isPlainObject(recParsed)) {
          recStale = Math.max(0, now - recSt.mtimeMs) >= options.recoverStaleMs;
        } else {
          const recPid = typeof recParsed.pid === "number" ? recParsed.pid : -1;
          const recStart =
            typeof recParsed.startedAtMs === "number" ? recParsed.startedAtMs : recSt.mtimeMs;
          recStale = !isPidAlive(recPid, options.killFn) || Math.max(0, now - recStart) >= options.recoverStaleMs;
        }
      }
      if (recStale) {
        await unlink(recoverPath).catch(() => {});
      }
    } catch (recErr) {
      if (errorCode(recErr) !== "ENOENT") {
        throw recErr;
      }
    }
    return false;
  }

  try {
    /** @type {DshFsStats} */
    let curSt;
    try {
      curSt = await lstat(lockPath);
    } catch (err) {
      if (errorCode(err) === "ENOENT") {
        return true;
      }
      throw err;
    }
    if (curSt.isSymbolicLink() || !curSt.isFile()) {
      throw new Error("Refusing non-regular or symbolic link .install.lock file.");
    }

    let curRaw = "";
    try {
      curRaw = await readFile(lockPath, "utf8");
    } catch (err) {
      if (errorCode(err) === "ENOENT") {
        return true;
      }
      throw err;
    }

    if (expectedSnapshot.kind === "json") {
      /** @type {unknown} */
      let curParsed = null;
      try {
        curParsed = JSON.parse(curRaw);
      } catch {
        curParsed = null;
      }
      if (!isPlainObject(curParsed) || curParsed.nonce !== expectedSnapshot.nonce) {
        return false;
      }
    } else {
      if (curSt.ino !== expectedSnapshot.ino || curSt.mtimeMs !== expectedSnapshot.mtimeMs) {
        return false;
      }
      if (curRaw.trim()) {
        try {
          const maybeValid = JSON.parse(curRaw);
          if (isPlainObject(maybeValid)) {
            return false;
          }
        } catch {
          // Still corrupt; safe to break.
        }
      }
    }

    const stalePath = join(
      runtimeRoot,
      `.install.lock.stale-${options.pid}-${randomBytes(6).toString("hex")}`,
    );
    try {
      await rename(lockPath, stalePath);
    } catch (err) {
      const code = errorCode(err);
      if (code === "ENOENT") {
        return true;
      }
      if (options.platform === "win32" && (code === "EBUSY" || code === "EPERM")) {
        return false;
      }
      throw err;
    }
    await unlink(stalePath).catch(() => {});
    return true;
  } finally {
    await releaseLockByNonce(recoverPath, recoverNonce, {
      platform: options.platform,
      getuid: options.getuid,
    });
  }
}

/**
 * @param {number} ms
 * @returns {Promise<void>}
 */
function sleep(ms) {
  return new Promise((resolvePromise) => {
    setTimeout(resolvePromise, ms);
  });
}

/**
 * Acquire the exclusive `~/.essay-writer/dsh-runtime/.install.lock` (`O_CREAT | O_EXCL`, `0o600`),
 * handling transient 0-byte reads, immediate dead-PID recovery, 15-min stale backstop,
 * sibling `.ready` fast completion, and `.install-error.json` fast-fail.
 *
 * @param {string} runtimeRoot
 * @param {{
 *   expected: { version: string, wheel_sha256: string, requirements_sha256: string },
 *   checkReady: () => Promise<{ ready: boolean, venvPython?: string }>,
 *   nowFn?: () => number,
 *   sleepFn?: (ms: number) => Promise<void>,
 *   killFn?: (pid: number, signal?: number | string) => boolean,
 *   pid?: number,
 *   platform?: string,
 *   getuid?: (() => number) | undefined,
 *   staleMs?: number,
 *   initGraceMs?: number,
 *   corruptStaleMs?: number,
 *   waitTimeoutMs?: number,
 *   pollIntervalMs?: number,
 *   errorTtlMs?: number,
 *   runtimeDirSegments?: readonly string[],
 * }} options
 * @returns {Promise<
 *   | { status: "acquired", nonce: string, release: () => Promise<void> }
 *   | { status: "ready", venvPython: string }
 * >}
 */
export async function acquireInstallLock(runtimeRoot, options) {
  const nowFn = options.nowFn || (() => Date.now());
  const sleepFn = options.sleepFn || sleep;
  const killFn = options.killFn || process.kill;
  const pid = options.pid ?? process.pid;
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  const staleMs = options.staleMs ?? LOCK_STALE_MS;
  const initGraceMs = options.initGraceMs ?? LOCK_INIT_GRACE_MS;
  const corruptStaleMs = options.corruptStaleMs ?? LOCK_CORRUPT_STALE_MS;
  const waitTimeoutMs = options.waitTimeoutMs ?? LOCK_WAIT_TIMEOUT_MS;
  const pollIntervalMs = options.pollIntervalMs ?? LOCK_POLL_INTERVAL_MS;
  const errorTtlMs = options.errorTtlMs ?? INSTALL_ERROR_TTL_MS;
  const runtimeDirSegments = resolveRuntimeDirSegments(options.runtimeDirSegments);

  const lockPath = join(runtimeRoot, ".install.lock");
  const deadline = nowFn() + waitTimeoutMs;
  let waitedOnOther = false;

  while (true) {
    if (waitedOnOther) {
      const preOpenReady = await options.checkReady();
      if (preOpenReady.ready && preOpenReady.venvPython) {
        return { status: "ready", venvPython: preOpenReady.venvPython };
      }
    }
    const nonce = randomBytes(12).toString("hex");
    const flags = fsConstants.O_CREAT | fsConstants.O_EXCL | fsConstants.O_WRONLY | O_NOFOLLOW;
    try {
      const handle = await open(lockPath, flags, 0o600);
      try {
        if (platform !== "win32") {
          await handle.chmod(0o600);
        }
        const lockBody = JSON.stringify({ pid, startedAtMs: nowFn(), nonce }) + "\n";
        await handle.writeFile(lockBody, { encoding: "utf8" });
      } catch (writeErr) {
        await handle.close().catch(() => {});
        await unlink(lockPath).catch(() => {});
        throw writeErr;
      }
      await handle.close();

      // If we acquired after waiting for a sibling that just failed, propagate its error immediately.
      if (waitedOnOther) {
        const siblingErr = await readFreshInstallError(runtimeRoot, options.expected, {
          nowFn,
          ttlMs: errorTtlMs,
          platform,
          getuid,
        });
        if (siblingErr) {
          await releaseLockByNonce(lockPath, nonce, { platform, getuid });
          throw new Error(siblingErr);
        }
      }

      return {
        status: "acquired",
        nonce,
        release: async () => {
          await releaseLockByNonce(lockPath, nonce, { platform, getuid });
        },
      };
    } catch (err) {
      if (errorCode(err) !== "EEXIST") {
        throw err;
      }
    }

    waitedOnOther = true;

    // Check if the lock-holder already finished and committed `.ready`.
    const readyCheck = await options.checkReady();
    if (readyCheck.ready && readyCheck.venvPython) {
      return { status: "ready", venvPython: readyCheck.venvPython };
    }

    // Check if a sibling recently wrote a fresh install error.
    const freshErr = await readFreshInstallError(runtimeRoot, options.expected, {
      nowFn,
      ttlMs: errorTtlMs,
      platform,
      getuid,
    });
    if (freshErr) {
      throw new Error(freshErr);
    }

    // Inspect existing lockfile (refusing symlinks).
    /** @type {DshFsStats | null} */
    let lockSt = null;
    try {
      lockSt = await lstat(lockPath);
    } catch (err) {
      if (errorCode(err) === "ENOENT") {
        // Lock was released between open and lstat; retry immediately.
        continue;
      }
      throw err;
    }
    if (lockSt.isSymbolicLink() || !lockSt.isFile()) {
      throw new Error("Refusing non-regular or symbolic link .install.lock file.");
    }

    let rawLock = "";
    try {
      rawLock = await readFile(lockPath, "utf8");
    } catch (err) {
      if (errorCode(err) === "ENOENT") {
        continue;
      }
      throw err;
    }

    const now = nowFn();
    const mtimeAge = Math.max(0, now - lockSt.mtimeMs);
    const recoverOpts = {
      nowFn,
      killFn,
      pid,
      platform,
      getuid,
      recoverStaleMs: corruptStaleMs,
    };

    if (!rawLock.trim()) {
      // Transient 0-byte window right after O_CREAT|O_EXCL before write completes.
      if (mtimeAge >= corruptStaleMs) {
        const broke = await breakStaleLock(
          runtimeRoot,
          lockPath,
          { kind: "corrupt", ino: lockSt.ino, mtimeMs: lockSt.mtimeMs },
          recoverOpts,
        );
        if (broke) {
          continue;
        }
      }
    } else {
      /** @type {unknown} */
      let parsed = null;
      try {
        parsed = JSON.parse(rawLock);
      } catch {
        parsed = null;
      }
      if (!isPlainObject(parsed)) {
        if (mtimeAge >= Math.max(initGraceMs, corruptStaleMs)) {
          const broke = await breakStaleLock(
            runtimeRoot,
            lockPath,
            { kind: "corrupt", ino: lockSt.ino, mtimeMs: lockSt.mtimeMs },
            recoverOpts,
          );
          if (broke) {
            continue;
          }
        }
      } else {
        const ownerPid = typeof parsed.pid === "number" ? parsed.pid : -1;
        const ownerNonce = typeof parsed.nonce === "string" ? parsed.nonce : "";
        const startedAtMs = typeof parsed.startedAtMs === "number" ? parsed.startedAtMs : lockSt.mtimeMs;
        const ageMs = Math.max(0, now - startedAtMs);
        const alive = isPidAlive(ownerPid, killFn);
        if (!alive || ageMs >= staleMs) {
          /** @type {StaleLockSnapshot} */
          const snapshot = ownerNonce
            ? { kind: "json", nonce: ownerNonce, ino: lockSt.ino, mtimeMs: lockSt.mtimeMs }
            : { kind: "corrupt", ino: lockSt.ino, mtimeMs: lockSt.mtimeMs };
          const broke = await breakStaleLock(runtimeRoot, lockPath, snapshot, recoverOpts);
          if (broke) {
            continue;
          }
        }
      }
    }

    if (now >= deadline) {
      throw new Error(
        "Timed out waiting for another Essay Writer runtime bootstrap to finish. " +
          `Restart the app or remove ~/${runtimeDirSegments.join("/")}/.install.lock if no install is running.`,
      );
    }
    await sleepFn(pollIntervalMs);
  }
}

/**
 * Unlink `.install.lock` only if it is still a regular non-symlink file carrying our `nonce`.
 *
 * @param {string} lockPath
 * @param {string} nonce
 * @param {{ platform?: string, getuid?: (() => number) | undefined }} options
 */
async function releaseLockByNonce(lockPath, nonce, options) {
  try {
    const st = await statConfinedFile(lockPath, options);
    if (!st) {
      return;
    }
    const text = await readFile(lockPath, "utf8");
    const parsed = JSON.parse(text);
    if (isPlainObject(parsed) && parsed.nonce === nonce) {
      await unlink(lockPath);
    }
  } catch {
    // Best-effort release: never mask original error.
  }
}

/**
 * Strip trailing path separators while preserving POSIX `/` or Windows drive root `C:\`.
 *
 * @param {string} value
 * @param {boolean} isWin
 * @returns {string}
 */
function stripTrailingSep(value, isWin) {
  if (isWin) {
    const norm = win32Path.normalize(value);
    if (/^[A-Za-z]:\\$/.test(norm)) {
      return norm;
    }
    return norm.replace(/[\\/]+$/, "");
  }
  const norm = normalize(value);
  if (norm === "/") {
    return "/";
  }
  return norm.replace(/\/+$/, "");
}

/**
 * Determine whether `dirPath` is a stop-walk root where upward Desktop Python discovery must halt.
 *
 * @param {string} dirPath
 * @param {{ platform?: string, env?: Record<string, string | undefined>, tempDir?: string }} [options]
 * @returns {Promise<boolean>}
 */
export async function isStopWalkRoot(dirPath, options = {}) {
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;
  const isWin = platform === "win32";
  const tempRoot = stripTrailingSep(options.tempDir ?? tmpdir(), isWin);
  const norm = stripTrailingSep(dirPath, isWin);

  if ((isWin ? win32Path.dirname(norm) : dirname(norm)) === norm) {
    return true;
  }
  if (isWin) {
    const lower = norm.toLowerCase();
    const sysRoot = (env.SystemRoot || env.SYSTEMROOT || "C:\\Windows").trim();
    const sysDrive = (env.SystemDrive || env.SYSTEMDRIVE || "C:").trim();
    const userProfile = (env.USERPROFILE || "").trim();
    const userProfileParent =
      userProfile && !CONTROL_CHAR_RE.test(userProfile) ? win32Path.dirname(userProfile) : "";
    const stops = [
      tempRoot,
      sysRoot,
      `${stripTrailingSep(sysRoot, true)}\\Temp`,
      (env.ProgramData || "C:\\ProgramData").trim(),
      (env.ProgramFiles || "C:\\Program Files").trim(),
      (env["ProgramFiles(x86)"] || "C:\\Program Files (x86)").trim(),
      (env.PUBLIC || `${sysDrive}\\Users\\Public`).trim(),
      (env.LOCALAPPDATA || "").trim(),
      userProfile,
      userProfileParent,
      (env.TEMP || "").trim(),
      (env.TMP || "").trim(),
    ]
      .filter((s) => s && !CONTROL_CHAR_RE.test(s))
      .map((s) => stripTrailingSep(s, true).toLowerCase());
    if (stops.includes(lower)) {
      return true;
    }
  } else {
    if (POSIX_STOP_WALK_ROOTS.has(norm) || norm === tempRoot) {
      return true;
    }
  }

  try {
    const st = await lstat(dirPath);
    if (st.isSymbolicLink() || !st.isDirectory()) {
      return true;
    }
    if (!isWin && (st.mode & 0o002) !== 0) {
      return true;
    }
  } catch {
    return true;
  }
  return false;
}

/**
 * Resolve symlink target for `executablePath` when available, falling back to `executablePath`.
 *
 * @param {string} executablePath
 * @returns {Promise<string>}
 */
export async function realpathOrSelf(executablePath) {
  try {
    return realpathSync(executablePath);
  } catch {
    return executablePath;
  }
}

/**
 * Detect whether a macOS Python binary is signed with Hardened Runtime + a real
 * TeamIdentifier without `com.apple.security.cs.disable-library-validation`, which
 * blocks loading third-party native extensions (e.g. `cryptography._rust.abi3.so`).
 *
 * @param {string} executablePath
 * @param {{
 *   platform?: string,
 *   cwd?: string,
 *   env?: Record<string, string>,
 *   spawnImpl?: typeof spawn,
 *   timeoutMs?: number,
 * }} [options]
 * @returns {Promise<CodesignCheckResult>}
 */
export async function checkDarwinLibraryValidation(executablePath, options = {}) {
  const platform = options.platform ?? process.platform;
  if (platform !== "darwin") {
    return { blocked: false, reason: "" };
  }
  const realExe = await realpathOrSelf(executablePath);
  const res = await runCapturedProcess(
    "/usr/bin/codesign",
    ["-dv", "--entitlements", ":-", realExe],
    {
      cwd: options.cwd,
      env: options.env ?? buildBootstrapEnv(process.env, platform),
      timeoutMs: options.timeoutMs ?? PYTHON_PROBE_TIMEOUT_MS,
      spawnImpl: options.spawnImpl,
    },
  );
  if (res.timedOut || res.code !== 0) {
    return { blocked: false, reason: "" };
  }
  const combined = `${res.stdout}\n${res.stderr}`;
  const hasRuntimeFlag = /\bflags=0x[0-9a-f]+\([^)]*\bruntime\b[^)]*\)|\bflags=[^\r\n]*\bruntime\b/i.test(
    combined,
  );
  if (!hasRuntimeFlag) {
    return { blocked: false, reason: "" };
  }
  const teamMatch = combined.match(/^TeamIdentifier=([^\r\n]+)$/m);
  const teamId = teamMatch && teamMatch[1] ? teamMatch[1].trim() : "";
  if (!teamId || teamId.toLowerCase() === "not set") {
    return { blocked: false, reason: "" };
  }
  const hasXmlDisable =
    /<key>\s*com\.apple\.security\.cs\.disable-library-validation\s*<\/key>\s*<true\s*\/>/i.test(
      combined,
    );
  const hasTextDisable =
    /\[Key\]\s*com\.apple\.security\.cs\.disable-library-validation\s+(?:\[Value\]\s+)?\[Bool\]\s*true\b/i.test(
      combined,
    );
  if (hasXmlDisable || hasTextDisable) {
    return { blocked: false, reason: "" };
  }
  return { blocked: true, reason: "hardened-runtime-library-validation" };
}

/**
 * @param {string} value
 * @param {string} platform
 * @returns {string}
 */
export function stripWin32VerbatimDrivePrefix(value, platform) {
  if (platform !== "win32") {
    return value;
  }
  return value.replace(/^\\\\\?\\(?=[A-Za-z]:\\)/, "");
}

/**
 * @param {string} value
 * @param {string} platform
 * @returns {boolean}
 */
export function isAbsoluteNonUncPath(value, platform) {
  if (platform === "win32") {
    const stripped = stripWin32VerbatimDrivePrefix(value, platform);
    if (/^[\\/]{2}/.test(stripped)) {
      return false;
    }
    return win32Path.isAbsolute(stripped);
  }
  return isAbsolute(value);
}

/**
 * @param {string} targetPath
 * @param {string} [platform]
 * @param {(p: string) => Promise<string> | string} [realpathImpl]
 * @returns {Promise<string>}
 */
async function resolveNativeRealpath(targetPath, platform = process.platform, realpathImpl) {
  /** @type {string} */
  let resolved;
  if (typeof realpathImpl === "function") {
    resolved = await realpathImpl(targetPath);
  } else if (typeof realpathSync.native === "function") {
    resolved = realpathSync.native(targetPath);
  } else {
    resolved = await realpath(targetPath);
  }
  return stripWin32VerbatimDrivePrefix(resolved, platform);
}

/**
 * @param {string} value
 * @param {string} platform
 * @returns {string}
 */
function normalizeForComparison(value, platform) {
  const isWin = platform === "win32";
  const stripped = stripWin32VerbatimDrivePrefix(value, platform);
  const cleaned = stripTrailingSep(stripped, isWin);
  return isWin ? cleaned.toLowerCase() : cleaned;
}

/**
 * @param {string} a
 * @param {string} b
 * @param {string} platform
 * @returns {boolean}
 */
function isSameNormalizedPath(a, b, platform) {
  return normalizeForComparison(a, platform) === normalizeForComparison(b, platform);
}

/**
 * Check component-wise whether `targetPath` lies strictly inside `baseDir` (never bare string prefix).
 *
 * @param {string} targetPath
 * @param {string} baseDir
 * @param {string} platform
 * @returns {boolean}
 */
function isPathInsideDir(targetPath, baseDir, platform) {
  const isWin = platform === "win32";
  const sep = isWin ? "\\" : "/";
  const baseNorm = normalizeForComparison(baseDir, platform);
  const targetNorm = normalizeForComparison(targetPath, platform);
  const baseParts = baseNorm.split(sep).filter(Boolean);
  const targetParts = targetNorm.split(sep).filter(Boolean);
  if (targetParts.length <= baseParts.length) {
    return false;
  }
  for (let i = 0; i < baseParts.length; i += 1) {
    if (targetParts[i] !== baseParts[i]) {
      return false;
    }
  }
  return true;
}

/**
 * Look up an environment variable key case-insensitively.
 *
 * @param {Record<string, string | undefined>} env
 * @param {string} targetKey
 * @returns {string}
 */
function getEnvCaseInsensitive(env, targetKey) {
  const upper = targetKey.toUpperCase();
  for (const [k, v] of Object.entries(env)) {
    if (k.toUpperCase() === upper && typeof v === "string" && v.trim()) {
      return v.trim();
    }
  }
  return "";
}

/**
 * Resolve and verify the absolute Windows `System32\tar.exe` binary (refusing UNC,
 * relative, traversal, missing, or symlinked SystemRoot / System32 / tar.exe).
 *
 * @param {Record<string, string | undefined>} rawEnv
 * @returns {Promise<string>}
 */
async function resolveWindowsTarExe(rawEnv) {
  const sysRootRaw =
    getEnvCaseInsensitive(rawEnv, "SystemRoot") ||
    getEnvCaseInsensitive(rawEnv, "WINDIR") ||
    "C:\\Windows";
  if (
    !sysRootRaw ||
    CONTROL_CHAR_RE.test(sysRootRaw) ||
    /^[\\/]{2}/.test(sysRootRaw) ||
    sysRootRaw.split(/[\\/]+/).includes("..") ||
    !isAbsolute(sysRootRaw) ||
    (process.platform === "win32" && !/^[A-Za-z]:[\\/]/.test(sysRootRaw))
  ) {
    throw new Error("Windows SystemRoot is invalid; cannot locate System32\\tar.exe.");
  }
  let rootSt;
  try {
    rootSt = await lstat(sysRootRaw);
  } catch (err) {
    throw new Error(`Windows SystemRoot is unavailable: ${errorMessage(err)}`);
  }
  if (rootSt.isSymbolicLink() || !rootSt.isDirectory()) {
    throw new Error("Refusing symbolic link or non-directory at Windows SystemRoot.");
  }
  const sys32Dir = join(sysRootRaw, "System32");
  let sys32St;
  try {
    sys32St = await lstat(sys32Dir);
  } catch (err) {
    throw new Error(`Windows System32 directory is unavailable: ${errorMessage(err)}`);
  }
  if (sys32St.isSymbolicLink() || !sys32St.isDirectory()) {
    throw new Error("Refusing symbolic link or non-directory at Windows System32.");
  }
  const tarPath = join(sys32Dir, "tar.exe");
  let tarSt;
  try {
    tarSt = await lstat(tarPath);
  } catch (err) {
    throw new Error(`Windows System32\\tar.exe is unavailable: ${errorMessage(err)}`);
  }
  if (tarSt.isSymbolicLink() || !tarSt.isFile()) {
    throw new Error("Refusing symbolic link or non-regular file at Windows System32\\tar.exe.");
  }
  return tarPath;
}

/**
 * Scan a directory non-recursively for confined non-symlink `cpython-3.12+` Python binaries.
 *
 * @param {string} baseDir
 * @param {boolean} isWin
 * @param {{
 *   requireConfined?: boolean,
 *   homeDir?: string,
 *   segments?: readonly string[],
 *   platform?: string,
 *   getuid?: (() => number) | undefined,
 *   realpathImpl?: (p: string) => Promise<string> | string,
 * }} [options]
 * @returns {Promise<string[]>}
 */
async function scanManagedPythonDir(baseDir, isWin, options = {}) {
  const platform = options.platform ?? (isWin ? "win32" : process.platform);
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  const isPosix = platform !== "win32";
  /** @type {string} */
  let rootDir = baseDir;
  if (options.requireConfined && options.homeDir && options.segments) {
    try {
      rootDir = await ensureConfinedDir(options.homeDir, options.segments, {
        create: false,
        platform,
        getuid,
      });
    } catch {
      return [];
    }
  } else {
    try {
      const rootSt = await lstat(rootDir);
      if (rootSt.isSymbolicLink() || !rootSt.isDirectory()) {
        return [];
      }
      if (isPosix) {
        if (typeof getuid === "function" && rootSt.uid !== getuid()) {
          return [];
        }
        if ((rootSt.mode & 0o022) !== 0) {
          return [];
        }
      }
    } catch {
      return [];
    }
  }

  /** @type {string[]} */
  let entries;
  try {
    entries = await readdir(rootDir);
  } catch {
    return [];
  }

  /** @type {Array<{ minor: number, name: string, pyPath: string }>} */
  const matches = [];
  for (const name of entries.slice(0, MAX_MANAGED_PYTHON_SCAN)) {
    const m = PYTHON_PROBE_RE.exec(name);
    if (!m || !m[1] || CONTROL_CHAR_RE.test(name)) {
      continue;
    }
    const subDir = join(rootDir, name);
    /** @type {string} */
    let realSubDir;
    try {
      const subSt = await lstat(subDir);
      if (subSt.isSymbolicLink() || !subSt.isDirectory()) {
        continue;
      }
      if (isPosix) {
        if (typeof getuid === "function" && subSt.uid !== getuid()) {
          continue;
        }
        if ((subSt.mode & 0o022) !== 0) {
          continue;
        }
        const binDir = join(subDir, "bin");
        const binSt = await lstat(binDir);
        if (binSt.isSymbolicLink() || !binSt.isDirectory()) {
          continue;
        }
        if (typeof getuid === "function" && binSt.uid !== getuid()) {
          continue;
        }
        if ((binSt.mode & 0o022) !== 0) {
          continue;
        }
      }
      realSubDir = await resolveNativeRealpath(subDir, platform, options.realpathImpl);
    } catch {
      continue;
    }
    const pyPath = isWin ? join(subDir, "python.exe") : join(subDir, "bin", "python3");
    try {
      const pySt = await stat(pyPath);
      if (!pySt.isFile()) {
        continue;
      }
      if (isPosix) {
        if (typeof getuid === "function" && pySt.uid !== getuid()) {
          continue;
        }
        if ((pySt.mode & 0o022) !== 0) {
          continue;
        }
      }
      const realPy = await resolveNativeRealpath(pyPath, platform, options.realpathImpl);
      if (!isPathInsideDir(realPy, realSubDir, platform)) {
        continue;
      }
      matches.push({ minor: Number(m[1]), name, pyPath: isWin ? realPy : pyPath });
    } catch {
      continue;
    }
  }
  matches.sort((a, b) => b.minor - a.minor || b.name.localeCompare(a.name));
  return matches.map((item) => item.pyPath);
}

/**
 * Build prioritized Python 3.12+ discovery candidates:
 * 1. Previously launcher-provisioned private Python under `~/.essay-writer/dsh-runtime/python/`.
 * 2. DSH bundled Python (`DSH_PRIMARY_RUNTIME`, `$DSH_HOME/dsh-runtimes/dsh-primary-runtime/...`,
 *    packaged Desktop `resources/runtime/primary-runtime/...` via bounded upward sibling walk).
 * 3. On macOS, standard trusted Python 3.12+ locations (Homebrew, `/usr/local/bin`, Python.org
 *    framework, `~/.local/bin`, and `~/.local/share/uv/python/`).
 * 4. System Python fallbacks (`python3.15`..`python3.12`, `python3`, `python`, plus `py -3.x` on Windows).
 *
 * @param {{
 *   platform?: string,
 *   homeDir?: string,
 *   runtimeDirSegments?: readonly string[],
 *   execPath?: string,
 *   env?: Record<string, string | undefined>,
 *   tempDir?: string,
 *   getuid?: (() => number) | undefined,
 *   realpathImpl?: (p: string) => Promise<string> | string,
 *   includeSystem?: boolean,
 * }} [options]
 * @returns {Promise<PythonCandidate[]>}
 */
export async function discoverPythonCandidates(options = {}) {
  const platform = options.platform ?? process.platform;
  const homeDir = options.homeDir ?? homedir();
  const runtimeDirSegments = resolveRuntimeDirSegments(options.runtimeDirSegments);
  const execPath = options.execPath ?? process.execPath;
  const env = options.env ?? process.env;
  const includeSystem = options.includeSystem !== false;
  const isWin = platform === "win32";
  const relPy = isWin
    ? ["dependencies", "python", "python.exe"]
    : ["dependencies", "python", "bin", "python3"];

  /** @type {PythonCandidate[]} */
  const candidates = [];
  /** @type {Set<string>} */
  const seen = new Set();

  /**
   * @param {string} command
   * @param {string[]} prefixArgs
   * @param {PythonSource} source
   */
  const pushCandidate = (command, prefixArgs, source) => {
    if (!command || CONTROL_CHAR_RE.test(command)) {
      return;
    }
    const key = `${command}\0${prefixArgs.join("\0")}`;
    if (seen.has(key)) {
      return;
    }
    seen.add(key);
    candidates.push({ command, prefixArgs, source });
  };

  /**
   * Check whether a candidate DSH bundled Python file exists (intra-bundle `bin/python3 -> python3.12`
   * symlink is allowed, so we use `stat`).
   *
   * @param {string} candidatePath
   */
  const pushIfFileExists = async (candidatePath) => {
    try {
      const st = await stat(candidatePath);
      if (st.isFile()) {
        pushCandidate(candidatePath, [], "dsh");
      }
    } catch {
      // Missing candidate is expected.
    }
  };

  const managedPythonSegments = [...runtimeDirSegments, "python"];
  const managedPaths = await scanManagedPythonDir(
    join(homeDir, ...managedPythonSegments),
    isWin,
    {
      requireConfined: true,
      homeDir,
      segments: managedPythonSegments,
      platform,
      getuid: options.getuid,
      realpathImpl: options.realpathImpl,
    },
  );
  for (const managedPy of managedPaths) {
    pushCandidate(managedPy, [], "managed");
  }

  // 2. Explicit DSH_PRIMARY_RUNTIME env var.
  const primaryRuntimeEnv = (env.DSH_PRIMARY_RUNTIME || "").trim();
  if (primaryRuntimeEnv && !CONTROL_CHAR_RE.test(primaryRuntimeEnv)) {
    await pushIfFileExists(join(primaryRuntimeEnv, ...relPy));
  }

  // 3. $DSH_HOME/dsh-runtimes/dsh-primary-runtime/dependencies/python/...
  const dshHomeRaw = (env.DSH_HOME || "").trim();
  const dshHome =
    dshHomeRaw && !CONTROL_CHAR_RE.test(dshHomeRaw) ? dshHomeRaw : join(homeDir, ".dsh");
  await pushIfFileExists(join(dshHome, "dsh-runtimes", "dsh-primary-runtime", ...relPy));

  // 4. Packaged Desktop app upward sibling walk from process.execPath (bounded by stop-walk roots).
  if (execPath && !CONTROL_CHAR_RE.test(execPath) && isAbsolute(execPath)) {
    let current = dirname(execPath);
    for (let depth = 0; depth < 6; depth += 1) {
      if (await isStopWalkRoot(current, { platform, env, tempDir: options.tempDir })) {
        break;
      }
      for (const prefix of [
        ["primary-runtime"],
        ["runtime", "primary-runtime"],
        ["resources", "runtime", "primary-runtime"],
        ["Resources", "runtime", "primary-runtime"],
      ]) {
        await pushIfFileExists(join(current, ...prefix, ...relPy));
      }
      const parent = dirname(current);
      if (parent === current) {
        break;
      }
      current = parent;
    }
  }

  if (includeSystem) {
    // 5. Standard trusted macOS Python 3.12+ locations (Electron GUI apps have minimal PATH).
    if (platform === "darwin") {
      const minors = ["3.15", "3.14", "3.13", "3.12"];
      for (const prefix of ["/opt/homebrew/bin", "/usr/local/bin"]) {
        for (const minor of minors) {
          pushCandidate(join(prefix, `python${minor}`), [], "system");
        }
        pushCandidate(join(prefix, "python3"), [], "system");
      }
      for (const minor of minors) {
        pushCandidate(
          join("/Library/Frameworks/Python.framework/Versions", minor, "bin", "python3"),
          [],
          "system",
        );
      }
      for (const minor of minors) {
        pushCandidate(join(homeDir, ".local", "bin", `python${minor}`), [], "system");
      }
      const uvUserPaths = await scanManagedPythonDir(
        join(homeDir, ".local", "share", "uv", "python"),
        false,
        {
          requireConfined: true,
          homeDir,
          segments: [".local", "share", "uv", "python"],
          platform,
          getuid: options.getuid,
          realpathImpl: options.realpathImpl,
        },
      );
      for (const uvPy of uvUserPaths) {
        pushCandidate(uvPy, [], "system");
      }
    }

    // 6. System Python fallbacks.
    if (isWin) {
      for (const ver of ["-3.15", "-3.14", "-3.13", "-3.12", "-3"]) {
        pushCandidate("py", [ver], "system");
      }
    }
    for (const name of ["python3.15", "python3.14", "python3.13", "python3.12", "python3", "python"]) {
      pushCandidate(name, [], "system");
    }
  }

  return candidates;
}

/**
 * Run a subprocess with `stdio: ["ignore", "pipe", "pipe"]`, `shell: false`, `windowsHide: true`,
 * and an enforced wall-clock timeout. NEVER writes to parent stdout.
 *
 * @param {string} command
 * @param {string[]} args
 * @param {{
 *   cwd?: string,
 *   env: Record<string, string>,
 *   timeoutMs: number,
 *   spawnImpl?: typeof spawn,
 * }} options
 * @returns {Promise<{ code: number | null, stdout: string, stderr: string, timedOut: boolean }>}
 */
export function runCapturedProcess(command, args, options) {
  const spawnFn = options.spawnImpl || spawn;
  return new Promise((resolvePromise) => {
    let stdout = "";
    let stderr = "";
    let settled = false;
    let timedOut = false;

    /** @type {ReturnType<typeof spawn>} */
    let child;
    try {
      child = spawnFn(command, args, {
        cwd: options.cwd,
        env: options.env,
        shell: false,
        stdio: ["ignore", "pipe", "pipe"],
        windowsHide: true,
      });
    } catch (err) {
      resolvePromise({ code: 1, stdout: "", stderr: errorMessage(err), timedOut: false });
      return;
    }

    const timer = setTimeout(() => {
      timedOut = true;
      try {
        child.kill("SIGKILL");
      } catch {
        // Ignore kill error on already exited child.
      }
    }, options.timeoutMs);

    if (child.stdout) {
      child.stdout.on("data", (chunk) => {
        if (stdout.length < 65_536) {
          stdout += typeof chunk === "string" ? chunk : new TextDecoder().decode(chunk);
        }
      });
    }
    if (child.stderr) {
      child.stderr.on("data", (chunk) => {
        if (stderr.length < 65_536) {
          stderr += typeof chunk === "string" ? chunk : new TextDecoder().decode(chunk);
        }
      });
    }

    child.on("error", (err) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      resolvePromise({ code: 1, stdout, stderr: stderr || errorMessage(err), timedOut });
    });

    child.on("close", (code) => {
      if (settled) {
        return;
      }
      settled = true;
      clearTimeout(timer);
      resolvePromise({ code, stdout, stderr, timedOut });
    });
  });
}

/**
 * @param {string} platform
 * @param {string} arch
 * @param {unknown} rawMachine
 * @returns {boolean}
 */
function isCompatiblePythonMachine(platform, arch, rawMachine) {
  if (typeof rawMachine !== "string" || !rawMachine.trim()) {
    return true;
  }
  const machine = rawMachine.trim().toLowerCase();
  if (platform === "darwin" && arch === "arm64") {
    return machine !== "x86_64" && machine !== "i386";
  }
  if (platform === "win32" && arch === "x64") {
    return machine !== "x86" && machine !== "i386" && machine !== "i686";
  }
  return true;
}

/**
 * Probe a single Python candidate for version >= 3.12, `venv`, `ensurepip`, architecture,
 * GIL compatibility, and macOS library validation.
 *
 * @param {PythonCandidate} cand
 * @param {{
 *   platform: string,
 *   arch: string,
 *   cwd?: string,
 *   bootstrapEnv: Record<string, string>,
 *   probeTimeoutMs: number,
 *   spawnImpl?: typeof spawn,
 *   codesignCheck: CodesignCheckFn,
 * }} options
 * @returns {Promise<SuitablePython | null>}
 */
async function probePythonCandidate(cand, options) {
  const probeCode =
    "import json, platform, sys, venv, ensurepip; " +
    "print(json.dumps({'version': list(sys.version_info[:3]), 'executable': sys.executable, " +
    "'machine': platform.machine(), 'gil_enabled': getattr(sys, '_is_gil_enabled', lambda: True)()}))";
  const res = await runCapturedProcess(
    cand.command,
    [...cand.prefixArgs, "-P", "-c", probeCode],
    {
      cwd: options.cwd,
      env: options.bootstrapEnv,
      timeoutMs: options.probeTimeoutMs,
      spawnImpl: options.spawnImpl,
    },
  );
  if (res.timedOut || res.code !== 0) {
    return null;
  }
  const lines = res.stdout.trim().split(/\r?\n/);
  const lastLine = lines[lines.length - 1] || "";
  try {
    const parsed = JSON.parse(lastLine);
    if (
      isPlainObject(parsed) &&
      Array.isArray(parsed.version) &&
      parsed.version.length >= 3 &&
      typeof parsed.version[0] === "number" &&
      typeof parsed.version[1] === "number" &&
      typeof parsed.version[2] === "number" &&
      typeof parsed.executable === "string" &&
      parsed.executable.trim() &&
      (parsed.version[0] > 3 || (parsed.version[0] === 3 && parsed.version[1] >= MIN_PYTHON_MINOR))
    ) {
      if (parsed.gil_enabled === false) {
        return null;
      }
      if (!isCompatiblePythonMachine(options.platform, options.arch, parsed.machine)) {
        return null;
      }
      const executable = parsed.executable.trim();
      const cs = await options.codesignCheck(executable, {
        platform: options.platform,
        cwd: options.cwd,
        env: options.bootstrapEnv,
        spawnImpl: options.spawnImpl,
        timeoutMs: options.probeTimeoutMs,
      });
      if (cs.blocked) {
        return null;
      }
      return {
        command: cand.command,
        prefixArgs: cand.prefixArgs,
        executable,
        version: [parsed.version[0], parsed.version[1], parsed.version[2]],
        source: cand.source,
      };
    }
  } catch {
    return null;
  }
  return null;
}

/**
 * Discover and probe the first working Python 3.12+ interpreter with `venv`, `ensurepip`,
 * and macOS library-validation compatibility.
 *
 * @param {{
 *   platform?: string,
 *   arch?: string,
 *   homeDir?: string,
 *   runtimeDirSegments?: readonly string[],
 *   execPath?: string,
 *   cwd?: string,
 *   env?: Record<string, string | undefined>,
 *   tempDir?: string,
 *   getuid?: (() => number) | undefined,
 *   spawnImpl?: typeof spawn,
 *   probeTimeoutMs?: number,
 *   codesignCheck?: CodesignCheckFn,
 *   realpathImpl?: (p: string) => Promise<string> | string,
 *   includeSystem?: boolean,
 * }} [options]
 * @returns {Promise<SuitablePython>}
 */
export async function findSuitablePython(options = {}) {
  const platform = options.platform ?? process.platform;
  const arch = options.arch ?? process.arch;
  const candidates = await discoverPythonCandidates(options);
  const bootstrapEnv = buildBootstrapEnv(options.env ?? process.env, platform);
  const probeTimeoutMs = options.probeTimeoutMs ?? PYTHON_PROBE_TIMEOUT_MS;
  const codesignCheck = options.codesignCheck || checkDarwinLibraryValidation;

  for (const cand of candidates) {
    const probed = await probePythonCandidate(cand, {
      platform,
      arch,
      cwd: options.cwd,
      bootstrapEnv,
      probeTimeoutMs,
      spawnImpl: options.spawnImpl,
      codesignCheck,
    });
    if (probed) {
      return probed;
    }
  }

  throw new Error(
    "No suitable Python 3.12+ interpreter (with venv and ensurepip) was found. " +
      "Install Python 3.12+ or update the host app to include a compatible Python runtime.",
  );
}

/**
 * Detect whether a Linux host uses musl libc (unsupported by the glibc `uv` archive).
 *
 * @param {{
 *   platform?: string,
 *   linuxLibDir?: string,
 *   detectMusl?: () => Promise<boolean> | boolean,
 *   spawnImpl?: typeof spawn,
 *   cwd?: string,
 *   env?: Record<string, string>,
 *   timeoutMs?: number,
 * }} [options]
 * @returns {Promise<boolean>}
 */
async function isLinuxMusl(options = {}) {
  const platform = options.platform ?? process.platform;
  if (platform !== "linux") {
    return false;
  }
  if (typeof options.detectMusl === "function") {
    return Boolean(await options.detectMusl());
  }
  const libDir = options.linuxLibDir ?? "/lib";
  try {
    const entries = await readdir(libDir);
    if (entries.some((name) => /^ld-musl-.*\.so\.1$/.test(name))) {
      return true;
    }
  } catch {
    // Missing libDir falls through to libc probe on real Linux.
  }
  if (!options.linuxLibDir && process.platform === "linux") {
    const env = options.env ?? buildBootstrapEnv(process.env, platform);
    const timeoutMs = options.timeoutMs ?? PYTHON_PROBE_TIMEOUT_MS;
    const gc = await runCapturedProcess("getconf", ["GNU_LIBC_VERSION"], {
      cwd: options.cwd,
      env,
      timeoutMs,
      spawnImpl: options.spawnImpl,
    });
    if (!gc.timedOut && gc.code === 0 && /glibc/i.test(gc.stdout)) {
      return false;
    }
    const lddRes = await runCapturedProcess("ldd", ["--version"], {
      cwd: options.cwd,
      env,
      timeoutMs,
      spawnImpl: options.spawnImpl,
    });
    const combined = `${lddRes.stdout}\n${lddRes.stderr}`;
    if (/musl/i.test(combined)) {
      return true;
    }
  }
  return false;
}

/**
 * Compare two `major.minor.patch` tuples. Returns true when `actual >= minimum`.
 *
 * @param {string} rawVersionOutput
 * @param {string} minVersion
 * @returns {boolean}
 */
function isUvVersionAtLeast(rawVersionOutput, minVersion) {
  const m = UV_VERSION_RE.exec(rawVersionOutput);
  const minParts = minVersion.split(".").map((s) => Number(s));
  if (!m || minParts.length < 3) {
    return false;
  }
  const act = [Number(m[1]), Number(m[2]), Number(m[3])];
  for (let i = 0; i < 3; i += 1) {
    if (act[i] > minParts[i]) {
      return true;
    }
    if (act[i] < minParts[i]) {
      return false;
    }
  }
  return true;
}

/**
 * Probe whether a confined `uv` binary runs cleanly and meets `UV_MIN_VERSION`.
 *
 * @param {string} uvBin
 * @param {{ cwd?: string, env: Record<string, string>, timeoutMs: number, spawnImpl?: typeof spawn }} options
 * @returns {Promise<boolean>}
 */
async function probeUvBinary(uvBin, options) {
  const res = await runCapturedProcess(uvBin, ["--version"], options);
  if (res.timedOut || res.code !== 0) {
    return false;
  }
  return isUvVersionAtLeast(`${res.stdout}\n${res.stderr}`, UV_MIN_VERSION);
}

/**
 * Copy strictly one verified regular non-symlink binary into `destDir/destName` atomically (`0o700` on POSIX).
 *
 * @param {string} srcPath
 * @param {string} destDir
 * @param {string} destName
 * @param {string} platform
 */
async function copySingleBinaryAtomic(srcPath, destDir, destName, platform) {
  assertSafeSegment(destName);
  const destPath = join(destDir, destName);
  try {
    const existing = await lstat(destPath);
    if (existing.isSymbolicLink() || !existing.isFile()) {
      throw new Error(`Refusing symbolic link or non-regular file at ${destName}.`);
    }
  } catch (err) {
    if (errorCode(err) !== "ENOENT") {
      throw err;
    }
  }
  const srcHandle = await open(srcPath, fsConstants.O_RDONLY | O_NOFOLLOW);
  /** @type {Uint8Array} */
  let bytes;
  try {
    const srcSt = await srcHandle.stat();
    if (!srcSt.isFile()) {
      throw new Error("Extracted uv binary is not a regular file.");
    }
    if (platform !== "win32" && srcSt.nlink !== 1) {
      throw new Error("Refusing hard-linked uv binary extracted from archive.");
    }
    if (srcSt.size <= 0 || srcSt.size > MAX_UV_BYTES) {
      throw new Error(`Extracted uv binary size is out of bounds (${srcSt.size} bytes).`);
    }
    const buf = new Uint8Array(srcSt.size);
    let pos = 0;
    while (pos < buf.byteLength) {
      const { bytesRead } = await srcHandle.read(buf, pos, buf.byteLength - pos, pos);
      if (bytesRead <= 0) {
        break;
      }
      pos += bytesRead;
    }
    if (pos !== buf.byteLength) {
      throw new Error(
        `Extracted uv binary size changed while reading (expected ${buf.byteLength} bytes, read ${pos}).`,
      );
    }
    bytes = buf;
  } finally {
    await srcHandle.close().catch(() => {});
  }
  const tmpName = `.${destName}.tmp-${process.pid}-${randomBytes(6).toString("hex")}`;
  const tmpPath = join(destDir, tmpName);
  const outFlags = fsConstants.O_CREAT | fsConstants.O_EXCL | fsConstants.O_WRONLY | O_NOFOLLOW;
  const outHandle = await open(tmpPath, outFlags, 0o700);
  try {
    if (platform !== "win32") {
      await outHandle.chmod(0o700);
    }
    await writeAll(outHandle, bytes);
  } catch (err) {
    await outHandle.close().catch(() => {});
    await unlink(tmpPath).catch(() => {});
    throw err;
  }
  await outHandle.close();
  try {
    await rename(tmpPath, destPath);
  } catch (err) {
    await unlink(tmpPath).catch(() => {});
    throw err;
  }
}

/**
 * @param {Record<string, string | undefined>} rawEnv
 * @returns {boolean}
 */
function isUvAutoProvisionOptedOut(rawEnv) {
  const noUvDownload = (rawEnv.ESSAY_WRITER_DSH_NO_UV_DOWNLOAD || "").trim().toLowerCase();
  return noUvDownload === "1" || noUvDownload === "true" || noUvDownload === "yes";
}

/**
 * Return true when automatic private Python provisioning via pinned `uv` is
 * enabled and supported on the target platform/arch.
 *
 * @param {{
 *   platform?: string,
 *   arch?: string,
 *   env?: Record<string, string | undefined>,
 *   cwd?: string,
 *   spawnImpl?: typeof spawn,
 *   probeTimeoutMs?: number,
 *   linuxLibDir?: string,
 *   detectMusl?: () => Promise<boolean> | boolean,
 * }} [options]
 * @returns {Promise<boolean>}
 */
export async function canAutoProvisionPrivatePython(options = {}) {
  const platform = options.platform ?? process.platform;
  const arch = options.arch ?? process.arch;
  const rawEnv = options.env ?? process.env;
  if (isUvAutoProvisionOptedOut(rawEnv)) {
    return false;
  }
  const releaseKey = `${platform}/${arch}`;
  if (!Object.prototype.hasOwnProperty.call(UV_RELEASES, releaseKey)) {
    return false;
  }
  if (platform === "linux") {
    const bootstrapEnv = buildBootstrapEnv(rawEnv, platform);
    const musl = await isLinuxMusl({
      platform,
      linuxLibDir: options.linuxLibDir,
      detectMusl: options.detectMusl,
      spawnImpl: options.spawnImpl,
      cwd: options.cwd,
      env: bootstrapEnv,
      timeoutMs: options.probeTimeoutMs ?? PYTHON_PROBE_TIMEOUT_MS,
    });
    if (musl) {
      return false;
    }
  }
  return true;
}

/**
 * Provision a private managed Python 3.12 under `~/.essay-writer/dsh-runtime/python/`
 * using hash-pinned `uv 0.13.7` when no compatible bundled or private Python 3.12+ exists.
 *
 * @param {{
 *   platform?: string,
 *   arch?: string,
 *   homeDir?: string,
 *   runtimeRoot?: string,
 *   runtimeDirSegments?: readonly string[],
 *   cwd?: string,
 *   env?: Record<string, string | undefined>,
 *   getuid?: (() => number) | undefined,
 *   fetchImpl?: typeof fetch,
 *   spawnImpl?: typeof spawn,
 *   downloadTimeoutMs?: number,
 *   pipTimeoutMs?: number,
 *   probeTimeoutMs?: number,
 *   codesignCheck?: CodesignCheckFn,
 *   realpathImpl?: (p: string) => Promise<string> | string,
 *   stderrWrite?: (s: string) => void,
 *   linuxLibDir?: string,
 *   detectMusl?: () => Promise<boolean> | boolean,
 *   uvReleaseOverride?: { filename: string, sha256: string },
 * }} [options]
 * @returns {Promise<SuitablePython>}
 */
export async function provisionPrivatePythonWithUv(options = {}) {
  const platform = options.platform ?? process.platform;
  const arch = options.arch ?? process.arch;
  const homeDir = options.homeDir ?? homedir();
  const runtimeDirSegments = resolveRuntimeDirSegments(options.runtimeDirSegments);
  const rawEnv = options.env ?? process.env;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  const probeTimeoutMs = options.probeTimeoutMs ?? PYTHON_PROBE_TIMEOUT_MS;
  const pipTimeoutMs = options.pipTimeoutMs ?? PIP_TIMEOUT_MS;
  const codesignCheck = options.codesignCheck || checkDarwinLibraryValidation;
  const bootstrapEnv = buildBootstrapEnv(rawEnv, platform);

  // 1. Respect explicit opt-out.
  if (isUvAutoProvisionOptedOut(rawEnv)) {
    throw new Error(
      "No suitable Python 3.12+ interpreter was found and ESSAY_WRITER_DSH_NO_UV_DOWNLOAD is set. " +
        "Install Python 3.12+ manually or unset ESSAY_WRITER_DSH_NO_UV_DOWNLOAD to enable automatic private Python provisioning.",
    );
  }

  // 2. Refuse musl Linux before downloading the glibc uv archive.
  if (platform === "linux") {
    const musl = await isLinuxMusl({
      platform,
      linuxLibDir: options.linuxLibDir,
      detectMusl: options.detectMusl,
      spawnImpl: options.spawnImpl,
      cwd: options.cwd,
      env: bootstrapEnv,
      timeoutMs: probeTimeoutMs,
    });
    if (musl) {
      throw new Error(
        "Automatic private Python provisioning via pinned uv is unavailable on musl Linux. " +
          "Install a glibc-compatible Python 3.12+ interpreter with venv and ensurepip.",
      );
    }
  }

  const releaseKey = `${platform}/${arch}`;
  const release =
    options.uvReleaseOverride ??
    (Object.prototype.hasOwnProperty.call(UV_RELEASES, releaseKey)
      ? UV_RELEASES[/** @type {keyof typeof UV_RELEASES} */ (releaseKey)]
      : null);
  if (!release) {
    throw new Error(
      `No pinned uv ${UV_VERSION} archive is configured for platform ${releaseKey}. Install Python 3.12+ manually.`,
    );
  }

  const runtimeRoot =
    options.runtimeRoot ??
    (await ensureConfinedDir(homeDir, runtimeDirSegments, {
      create: true,
      platform,
      getuid,
    }));
  const uvBinDir = await ensureConfinedDir(homeDir, [...runtimeDirSegments, "uv-bin"], {
    create: true,
    platform,
    getuid,
  });
  const pythonDir = await ensureConfinedDir(homeDir, [...runtimeDirSegments, "python"], {
    create: true,
    platform,
    getuid,
  });

  const isWin = platform === "win32";
  const uvExeName = isWin ? "uv.exe" : "uv";
  const uvBinPath = join(uvBinDir, uvExeName);
  const cwd = options.cwd ?? runtimeRoot;

  // 4. Reuse confined existing uv binary if valid and >= UV_MIN_VERSION; otherwise fetch + verify + extract.
  let haveValidUv = false;
  const existingUvSt = await statConfinedFile(uvBinPath, { platform, getuid });
  if (existingUvSt) {
    haveValidUv = await probeUvBinary(uvBinPath, {
      cwd,
      env: bootstrapEnv,
      timeoutMs: probeTimeoutMs,
      spawnImpl: options.spawnImpl,
    });
  }

  if (!haveValidUv) {
    const uvStagingName = `.uv-staging-${process.pid}-${randomBytes(6).toString("hex")}`;
    const uvStagingDir = await ensureConfinedDir(
      homeDir,
      [...runtimeDirSegments, uvStagingName],
      { create: true, platform, getuid },
    );
    try {
      const uvUrl = `${UV_DOWNLOAD_URL_PREFIX}${UV_VERSION}/${release.filename}`;
      await logBootstrap(
        runtimeRoot,
        `Downloading hash-pinned uv ${UV_VERSION} (${release.filename}) to provision private Python 3.12...`,
        { platform, getuid, stderrWrite: options.stderrWrite },
      );
      const archivePath = await downloadVerifiedAsset(
        uvUrl,
        release.sha256,
        uvStagingDir,
        release.filename,
        {
          fetchImpl: options.fetchImpl,
          maxBytes: MAX_UV_BYTES,
          timeoutMs: options.downloadTimeoutMs ?? DOWNLOAD_TIMEOUT_MS,
          platform,
          allowedPathPrefix: `${UV_DOWNLOAD_PREFIX}${UV_VERSION}/`,
          label: "uv release archive",
        },
      );

      const extractDir = await ensureConfinedDir(
        homeDir,
        [...runtimeDirSegments, uvStagingName, "extract"],
        { create: true, platform, getuid },
      );
      const tarCmd = isWin ? await resolveWindowsTarExe(rawEnv) : "/usr/bin/tar";
      const tarArgs = isWin
        ? ["-xf", archivePath, "-C", extractDir]
        : ["-xzf", archivePath, "-C", extractDir];
      const tarRes = await runCapturedProcess(tarCmd, tarArgs, {
        cwd: extractDir,
        env: bootstrapEnv,
        timeoutMs: pipTimeoutMs,
        spawnImpl: options.spawnImpl,
      });
      if (tarRes.timedOut || tarRes.code !== 0) {
        throw new Error(
          `Failed to extract uv archive: ${(tarRes.stderr || tarRes.stdout).trim() || `exit ${tarRes.code}`}`,
        );
      }

      // 5. Locate strictly the expected single binary, refusing symlinks and non-regular files.
      const extractRootSt = await lstat(extractDir);
      if (extractRootSt.isSymbolicLink() || !extractRootSt.isDirectory()) {
        throw new Error("Refusing symbolic link or non-directory uv extract root.");
      }
      const archiveStem = release.filename.replace(/\.(tar\.gz|zip)$/, "");
      const candidateRels = isWin
        ? [[uvExeName], [archiveStem, uvExeName]]
        : [[archiveStem, uvExeName]];

      /** @type {string | null} */
      let extractedUvPath = null;
      for (const relParts of candidateRels) {
        if (relParts.length === 2) {
          const parentPath = join(extractDir, relParts[0]);
          try {
            const pSt = await lstat(parentPath);
            if (pSt.isSymbolicLink()) {
              throw new Error("Refusing symbolic link directory extracted from uv archive.");
            }
            if (!pSt.isDirectory()) {
              continue;
            }
          } catch (err) {
            if (errorCode(err) === "ENOENT") {
              continue;
            }
            throw err;
          }
        }
        const candPath = join(extractDir, ...relParts);
        try {
          const cSt = await lstat(candPath);
          if (cSt.isSymbolicLink()) {
            throw new Error("Refusing symbolic link binary extracted from uv archive.");
          }
          if (!cSt.isFile()) {
            throw new Error("Expected regular uv binary in extracted archive.");
          }
          extractedUvPath = candPath;
          break;
        } catch (err) {
          if (errorCode(err) === "ENOENT") {
            continue;
          }
          throw err;
        }
      }
      if (!extractedUvPath) {
        throw new Error(`Expected ${uvExeName} binary was not found in extracted uv archive.`);
      }

      await copySingleBinaryAtomic(extractedUvPath, uvBinDir, uvExeName, platform);
      const okNewUv = await probeUvBinary(uvBinPath, {
        cwd,
        env: bootstrapEnv,
        timeoutMs: probeTimeoutMs,
        spawnImpl: options.spawnImpl,
      });
      if (!okNewUv) {
        await unlink(uvBinPath).catch(() => {});
        throw new Error(`Installed uv binary failed version probe (expected >= ${UV_MIN_VERSION}).`);
      }
    } finally {
      await rm(uvStagingDir, { recursive: true, force: true }).catch(() => {});
    }
  }

  // 6. Install private managed Python 3.12 strictly into ~/.essay-writer/dsh-runtime/python/.
  const uvEnv = {
    ...bootstrapEnv,
    UV_PYTHON_INSTALL_DIR: pythonDir,
    UV_PYTHON_PREFERENCE: "only-managed",
    UV_NO_CONFIG: "1",
    UV_NO_PROGRESS: "1",
  };
  const installRes = await runCapturedProcess(
    uvBinPath,
    ["python", "install", "3.12", "--install-dir", pythonDir],
    {
      cwd,
      env: uvEnv,
      timeoutMs: pipTimeoutMs,
      spawnImpl: options.spawnImpl,
    },
  );
  if (installRes.timedOut || installRes.code !== 0) {
    throw new Error(
      `Failed to install private Python 3.12 via uv: ${(installRes.stderr || installRes.stdout).trim() || `exit ${installRes.code}`}`,
    );
  }

  // 7. Locate installed managed Python and verify venv + ensurepip + codesign checks.
  // uvEnv already sets UV_PYTHON_PREFERENCE=only-managed; uv rejects combining --managed-python with --python-preference.
  const findRes = await runCapturedProcess(
    uvBinPath,
    ["python", "find", "3.12"],
    {
      cwd,
      env: uvEnv,
      timeoutMs: probeTimeoutMs,
      spawnImpl: options.spawnImpl,
    },
  );
  if (findRes.timedOut || findRes.code !== 0) {
    throw new Error(
      `Failed to locate provisioned Python 3.12 via uv: ${(findRes.stderr || findRes.stdout).trim() || `exit ${findRes.code}`}`,
    );
  }
  const foundLines = findRes.stdout.trim().split(/\r?\n/);
  const managedPyPath = (foundLines[foundLines.length - 1] || "").trim();
  if (
    !managedPyPath ||
    CONTROL_CHAR_RE.test(managedPyPath) ||
    !isAbsoluteNonUncPath(managedPyPath, platform)
  ) {
    throw new Error(
      "uv python find returned an invalid path or a path outside the confined runtime python directory.",
    );
  }
  const managedPyParent =
    platform === "win32" ? win32Path.dirname(managedPyPath) : dirname(managedPyPath);
  /** @type {string} */
  let realPythonDir;
  /** @type {string} */
  let realManagedPyParent;
  /** @type {string} */
  let realManagedPy;
  try {
    realPythonDir = await resolveNativeRealpath(pythonDir, platform, options.realpathImpl);
    realManagedPyParent = await resolveNativeRealpath(
      managedPyParent,
      platform,
      options.realpathImpl,
    );
    realManagedPy = await resolveNativeRealpath(managedPyPath, platform, options.realpathImpl);
  } catch (err) {
    throw new Error(
      `Provisioned private Python 3.12 path could not be resolved: ${errorMessage(err)}`,
    );
  }
  const parentConfined =
    isSameNormalizedPath(realManagedPyParent, realPythonDir, platform) ||
    isPathInsideDir(realManagedPyParent, realPythonDir, platform);
  if (
    !isAbsoluteNonUncPath(realManagedPy, platform) ||
    !parentConfined ||
    !isPathInsideDir(realManagedPy, realPythonDir, platform)
  ) {
    throw new Error(
      "Refusing Python path from uv python find outside the confined runtime python directory.",
    );
  }

  const probed = await probePythonCandidate(
    { command: realManagedPy, prefixArgs: [], source: "managed" },
    {
      platform,
      arch,
      cwd,
      bootstrapEnv,
      probeTimeoutMs,
      spawnImpl: options.spawnImpl,
      codesignCheck,
    },
  );
  if (!probed) {
    throw new Error(
      "Provisioned private Python 3.12 failed venv/ensurepip or macOS library-validation checks.",
    );
  }
  return probed;
}

/**
 * Write an entire byte buffer to `handle`, looping on partial writes and failing closed
 * if the underlying handle reports 0 or negative bytes written.
 *
 * @param {DshFileHandle} handle
 * @param {Uint8Array} chunk
 */
export async function writeAll(handle, chunk) {
  let offset = 0;
  while (offset < chunk.byteLength) {
    const { bytesWritten } = await handle.write(chunk, offset, chunk.byteLength - offset, null);
    if (!Number.isInteger(bytesWritten) || bytesWritten <= 0) {
      throw new Error("Short write failure while saving verified release wheel.");
    }
    offset += bytesWritten;
  }
}

/**
 * Download a verified GitHub release asset with manual redirect re-validation (max 3 hops),
 * streamed byte cap, timeout, zero auth/cookie headers, and SHA-256 verification.
 *
 * @param {string} assetUrl
 * @param {string} expectedSha256
 * @param {string} stagingDir
 * @param {string} filename
 * @param {{
 *   fetchImpl?: typeof fetch,
 *   maxBytes?: number,
 *   timeoutMs?: number,
 *   maxRedirects?: number,
 *   platform?: string,
 *   allowedPathPrefix?: string,
 *   label?: string,
 * }} [options]
 * @returns {Promise<string>}
 */
async function downloadVerifiedAsset(assetUrl, expectedSha256, stagingDir, filename, options = {}) {
  const allowedPathPrefix = options.allowedPathPrefix ?? GITHUB_DOWNLOAD_PREFIX;
  const label = options.label ?? "Release wheel";
  assertSafeSegment(filename);
  if (!SHA256_RE.test(expectedSha256)) {
    throw new Error(`Expected ${label} SHA-256 is invalid.`);
  }

  const fetchImpl = options.fetchImpl || globalThis.fetch;
  const maxBytes = options.maxBytes ?? MAX_WHEEL_BYTES;
  const timeoutMs = options.timeoutMs ?? DOWNLOAD_TIMEOUT_MS;
  const maxRedirects = options.maxRedirects ?? MAX_REDIRECTS;
  const platform = options.platform ?? process.platform;

  let currentUrl = validateGithubReleaseUrl(assetUrl, { allowedPathPrefix, label });

  const controller = new AbortController();
  const timeoutHandle = setTimeout(() => {
    controller.abort(new Error(`${label} download timed out after ${timeoutMs}ms.`));
  }, timeoutMs);

  const destPath = join(stagingDir, filename);

  try {
    /** @type {Response | null} */
    let finalResponse = null;

    for (let hop = 0; hop <= maxRedirects; hop += 1) {
      let response;
      try {
        response = await fetchImpl(currentUrl, {
          method: "GET",
          redirect: "manual",
          signal: controller.signal,
          headers: {
            "User-Agent": "dsh-essay-writer-launcher",
            Accept: "application/octet-stream",
          },
        });
      } catch (err) {
        if (controller.signal.aborted) {
          throw new Error(`${label} download timed out after ${timeoutMs}ms. Please retry.`);
        }
        throw new Error(
          `Network error while downloading ${label}: ${errorMessage(err)}. Check connectivity and retry.`,
        );
      }

      if (response.status >= 300 && response.status < 400) {
        const location = response.headers.get("location");
        if (!location) {
          throw new Error(`Release download redirect (${response.status}) was missing a Location header.`);
        }
        if (hop === maxRedirects) {
          throw new Error(`Release download exceeded maximum redirect hops (${maxRedirects}).`);
        }
        /** @type {string} */
        let nextUrl;
        try {
          nextUrl = new URL(location, currentUrl).href;
        } catch {
          throw new Error("Release download redirect Location header could not be resolved.");
        }
        currentUrl = validateGithubReleaseUrl(nextUrl, { allowedPathPrefix, label });
        continue;
      }

      if (response.status !== 200) {
        if (response.status === 404) {
          throw new Error(
            `${label} not found (HTTP 404). If a release was just published, wait a moment and reload the plugin.`,
          );
        }
        throw new Error(
          `Failed to download ${label} (HTTP ${response.status}). Please check network connectivity and retry.`,
        );
      }

      finalResponse = response;
      break;
    }

    if (!finalResponse) {
      throw new Error(`${label} download did not produce a valid HTTP 200 response.`);
    }

    const contentLengthRaw = finalResponse.headers.get("content-length");
    if (contentLengthRaw !== null) {
      const declared = Number(contentLengthRaw);
      if (Number.isFinite(declared) && declared > maxBytes) {
        throw new Error(`${label} exceeds maximum allowed size of ${maxBytes} bytes.`);
      }
    }

    const flags = fsConstants.O_CREAT | fsConstants.O_EXCL | fsConstants.O_WRONLY | O_NOFOLLOW;
    const handle = await open(destPath, flags, 0o600);
    const hasher = createHash("sha256");
    let totalBytes = 0;

    try {
      if (platform !== "win32") {
        await handle.chmod(0o600);
      }

      if (finalResponse.body && typeof finalResponse.body.getReader === "function") {
        const reader = finalResponse.body.getReader();
        while (true) {
          const { done, value } = await reader.read();
          if (done) {
            break;
          }
          if (!value || value.byteLength === 0) {
            continue;
          }
          totalBytes += value.byteLength;
          if (totalBytes > maxBytes) {
            await reader.cancel().catch(() => {});
            throw new Error(`${label} exceeded maximum allowed size of ${maxBytes} bytes.`);
          }
          hasher.update(value);
          await writeAll(handle, value);
        }
      } else {
        const buf = new Uint8Array(await finalResponse.arrayBuffer());
        totalBytes = buf.byteLength;
        if (totalBytes > maxBytes) {
          throw new Error(`${label} exceeded maximum allowed size of ${maxBytes} bytes.`);
        }
        hasher.update(buf);
        if (buf.byteLength > 0) {
          await writeAll(handle, buf);
        }
      }
    } catch (err) {
      await handle.close().catch(() => {});
      await unlink(destPath).catch(() => {});
      if (controller.signal.aborted) {
        throw new Error(`${label} download timed out after ${timeoutMs}ms. Please retry.`);
      }
      throw err;
    }

    await handle.close();

    const actualSha256 = hasher.digest("hex");
    if (actualSha256 !== expectedSha256) {
      await unlink(destPath).catch(() => {});
      throw new Error(
        `${label} SHA-256 verification failed (expected ${expectedSha256}, got ${actualSha256}).`,
      );
    }

    return destPath;
  } finally {
    clearTimeout(timeoutHandle);
  }
}

/**
 * Download the pinned release wheel with manual redirect re-validation (max 3 hops),
 * 32 MiB streamed byte cap, 120s timeout, zero auth/cookie headers, and SHA-256 verification.
 *
 * @param {string} wheelUrl
 * @param {string} expectedSha256
 * @param {string} stagingDir
 * @param {string} wheelFilename
 * @param {{
 *   fetchImpl?: typeof fetch,
 *   maxBytes?: number,
 *   timeoutMs?: number,
 *   maxRedirects?: number,
 *   platform?: string,
 * }} [options]
 * @returns {Promise<string>}
 */
export async function downloadVerifiedWheel(
  wheelUrl,
  expectedSha256,
  stagingDir,
  wheelFilename,
  options = {},
) {
  return downloadVerifiedAsset(wheelUrl, expectedSha256, stagingDir, wheelFilename, {
    ...options,
    allowedPathPrefix: GITHUB_DOWNLOAD_PREFIX,
    label: "Release wheel",
  });
}

/**
 * Verify a file inside an already-confined `0o700` venv directory is a regular non-symlink
 * file owned by the current user and not world-writable (allowing POSIX `umask 0002` `0o664`/`0o775`).
 *
 * @param {string} filePath
 * @param {{ platform?: string, getuid?: (() => number) | undefined }} [options]
 * @returns {Promise<DshFsStats | null>}
 */
async function statVenvMemberFile(filePath, options = {}) {
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  /** @type {DshFsStats} */
  let st;
  try {
    st = await lstat(filePath);
  } catch (err) {
    if (errorCode(err) === "ENOENT") {
      return null;
    }
    throw err;
  }
  if (st.isSymbolicLink() || !st.isFile()) {
    return null;
  }
  if (platform !== "win32") {
    if (typeof getuid === "function" && st.uid !== getuid()) {
      return null;
    }
    if ((st.mode & 0o002) !== 0) {
      return null;
    }
  }
  return st;
}

/**
 * @param {string} venvDir
 * @param {string} [platform]
 * @returns {string}
 */
export function getVenvConsoleScriptPath(venvDir, platform = process.platform) {
  return platform === "win32"
    ? join(venvDir, "Scripts", "essay-writer.exe")
    : join(venvDir, "bin", "essay-writer");
}

/**
 * Verify whether an existing `v<version>` runtime has a valid matching `.ready` marker,
 * confined `pyvenv.cfg` pointing to an existing base Python directory, live Python binary,
 * and confined `essay-writer` console script.
 *
 * @param {string} venvDir
 * @param {RuntimeManifest} manifest
 * @param {string} requirementsSha256
 * @param {{ platform?: string, getuid?: (() => number) | undefined }} [options]
 * @returns {Promise<{ ready: boolean, venvPython?: string }>}
 */
export async function checkVenvReady(venvDir, manifest, requirementsSha256, options = {}) {
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;

  let dirSt;
  try {
    dirSt = await lstat(venvDir);
  } catch (err) {
    if (errorCode(err) === "ENOENT") {
      return { ready: false };
    }
    throw err;
  }
  if (dirSt.isSymbolicLink() || !dirSt.isDirectory()) {
    throw new Error(`Refusing non-directory or symbolic link runtime folder: ${venvDir}`);
  }
  if (platform !== "win32") {
    if (typeof getuid === "function" && dirSt.uid !== getuid()) {
      throw new Error("Refusing runtime version directory not owned by current user.");
    }
    if ((dirSt.mode & 0o022) !== 0) {
      throw new Error("Refusing group- or world-writable runtime version directory.");
    }
  }

  const readyPath = join(venvDir, ".ready");
  let readySt;
  try {
    readySt = await statConfinedFile(readyPath, { platform, getuid });
  } catch {
    return { ready: false };
  }
  if (!readySt) {
    return { ready: false };
  }

  /** @type {unknown} */
  let readyData;
  try {
    readyData = JSON.parse(await readFile(readyPath, "utf8"));
  } catch {
    return { ready: false };
  }
  if (
    !isPlainObject(readyData) ||
    readyData.version !== manifest.version ||
    readyData.wheel_sha256 !== manifest.wheel_sha256 ||
    readyData.requirements_sha256 !== requirementsSha256
  ) {
    return { ready: false };
  }

  const venvPython = getVenvPythonPath(venvDir, platform);
  try {
    const pySt = await stat(venvPython);
    if (!pySt.isFile()) {
      return { ready: false };
    }
    if (platform !== "win32") {
      await access(venvPython, fsConstants.X_OK);
    }
  } catch {
    return { ready: false };
  }

  const pyvenvCfgPath = join(venvDir, "pyvenv.cfg");
  try {
    const cfgSt = await statVenvMemberFile(pyvenvCfgPath, { platform, getuid });
    if (!cfgSt || cfgSt.size <= 0) {
      return { ready: false };
    }
    const cfgText = await readFile(pyvenvCfgPath, "utf8");
    const homeMatch = cfgText.match(/^[ \t]*home[ \t]*=[ \t]*([^\r\n]+)$/m);
    const baseHome = homeMatch && homeMatch[1] ? homeMatch[1].trim() : "";
    if (!baseHome || CONTROL_CHAR_RE.test(baseHome)) {
      return { ready: false };
    }
    const baseHomeSt = await stat(baseHome);
    if (!baseHomeSt.isDirectory()) {
      return { ready: false };
    }
  } catch {
    return { ready: false };
  }

  const consoleScript = getVenvConsoleScriptPath(venvDir, platform);
  try {
    const scriptSt = await statVenvMemberFile(consoleScript, { platform, getuid });
    if (!scriptSt) {
      return { ready: false };
    }
    if (platform !== "win32") {
      await access(consoleScript, fsConstants.X_OK);
    }
  } catch {
    return { ready: false };
  }

  return { ready: true, venvPython };
}

/**
 * Best-effort cleanup of orphaned `.staging-*` and `.uv-staging-*` directories whose
 * embedded PID is dead or whose mtime exceeds `LOCK_STALE_MS`. Never follows symlinks.
 *
 * @param {string} runtimeRoot
 * @param {{
 *   activeStagingName?: string,
 *   nowFn?: () => number,
 *   killFn?: (pid: number, signal?: number | string) => boolean,
 *   staleMs?: number,
 * }} [options]
 */
export async function cleanupOrphanedStagingDirs(runtimeRoot, options = {}) {
  const activeStagingName = options.activeStagingName || "";
  const nowFn = options.nowFn || (() => Date.now());
  const killFn = options.killFn || process.kill;
  const staleMs = options.staleMs ?? LOCK_STALE_MS;
  try {
    const entries = await readdir(runtimeRoot);
    const now = nowFn();
    for (const entry of entries) {
      if (entry === activeStagingName) {
        continue;
      }
      const match = STAGING_DIR_RE.exec(entry);
      if (!match) {
        continue;
      }
      const pid = Number(match[1]);
      const fullPath = join(runtimeRoot, entry);
      /** @type {DshFsStats} */
      let st;
      try {
        st = await lstat(fullPath);
      } catch {
        continue;
      }
      if (st.isSymbolicLink() || !st.isDirectory()) {
        continue;
      }
      const ageMs = Math.max(0, now - st.mtimeMs);
      if (!isPidAlive(pid, killFn) || ageMs >= staleMs) {
        try {
          await rm(fullPath, { recursive: true, force: true });
        } catch {
          // Best-effort: skip EBUSY / EPERM on Windows or active processes.
        }
      }
    }
  } catch {
    // Cleanup is strictly best-effort.
  }
}

/**
 * Best-effort cleanup of old `v<version>` runtime directories, keeping the current
 * version, any preserved/pinned baselines, and the 2 most recent unpinned previous versions.
 * Refuses symlinks and skips EBUSY.
 *
 * @param {string} runtimeRoot
 * @param {string} currentDirName
 * @param {{
 *   keepPrevious?: number,
 *   preserveDirNames?: Iterable<string>,
 *   activeStagingName?: string,
 *   nowFn?: () => number,
 *   killFn?: (pid: number, signal?: number | string) => boolean,
 *   staleMs?: number,
 * }} [options]
 */
export async function cleanupOldRuntimeVersions(runtimeRoot, currentDirName, options = {}) {
  const keepPrevious = options.keepPrevious ?? 2;
  const validatedPreserve = resolvePreserveDirNames(options.preserveDirNames);
  const preserveSet = new Set(validatedPreserve ?? []);
  try {
    const entries = await readdir(runtimeRoot);
    /** @type {Array<{ name: string, fullPath: string, mtimeMs: number }>} */
    const candidates = [];
    for (const entry of entries) {
      if (
        entry === currentDirName ||
        preserveSet.has(entry) ||
        !RUNTIME_VERSION_DIR_RE.test(entry)
      ) {
        continue;
      }
      const fullPath = join(runtimeRoot, entry);
      try {
        const st = await lstat(fullPath);
        if (st.isSymbolicLink() || !st.isDirectory()) {
          continue;
        }
        let isPinned = false;
        try {
          const pinSt = await lstat(join(fullPath, ".pinned"));
          isPinned = !pinSt.isSymbolicLink() && pinSt.isFile();
        } catch {
          isPinned = false;
        }
        if (isPinned) {
          continue;
        }
        candidates.push({ name: entry, fullPath, mtimeMs: st.mtimeMs });
      } catch {
        continue;
      }
    }
    candidates.sort((a, b) => b.mtimeMs - a.mtimeMs || b.name.localeCompare(a.name));
    for (const stale of candidates.slice(keepPrevious)) {
      try {
        await rm(stale.fullPath, { recursive: true, force: true });
      } catch {
        // Best-effort: skip EBUSY / EPERM on Windows or active processes.
      }
    }
  } catch {
    // Cleanup is strictly best-effort.
  }
  await cleanupOrphanedStagingDirs(runtimeRoot, {
    activeStagingName: options.activeStagingName,
    nowFn: options.nowFn,
    killFn: options.killFn,
    staleMs: options.staleMs,
  });
}

/**
 * Spawn the verified MCP server with clean stdio handoff (`stdio: "inherit"`).
 *
 * @param {string} venvPython
 * @param {readonly string[]} mcpArgs
 * @param {{
 *   env?: Record<string, string | undefined>,
 *   platform?: string,
 *   spawnImpl?: typeof spawn,
 * }} [options]
 * @returns {Promise<number>}
 */
export function launchMcpServer(venvPython, mcpArgs, options = {}) {
  const spawnFn = options.spawnImpl || spawn;
  const platform = options.platform ?? process.platform;
  const launchEnv = buildLaunchEnv(options.env ?? process.env);

  return new Promise((resolvePromise, rejectPromise) => {
    const child = spawnFn(venvPython, ["-P", "-m", "essay_writer", ...mcpArgs], {
      stdio: "inherit",
      shell: false,
      windowsHide: true,
      env: launchEnv,
    });

    /** @type {(() => void) | null} */
    let onSigInt = null;
    /** @type {(() => void) | null} */
    let onSigTerm = null;

    const cleanupSignals = () => {
      if (onSigInt) {
        process.off("SIGINT", onSigInt);
        onSigInt = null;
      }
      if (onSigTerm) {
        process.off("SIGTERM", onSigTerm);
        onSigTerm = null;
      }
    };

    if (platform !== "win32") {
      onSigInt = () => {
        try {
          child.kill("SIGINT");
        } catch {
          // Ignore if already exited.
        }
      };
      onSigTerm = () => {
        try {
          child.kill("SIGTERM");
        } catch {
          // Ignore if already exited.
        }
      };
      process.on("SIGINT", onSigInt);
      process.on("SIGTERM", onSigTerm);
    }

    child.on("error", (err) => {
      cleanupSignals();
      rejectPromise(new Error(`Failed to launch Essay Writer MCP server: ${errorMessage(err)}`));
    });

    child.on("close", (code, signal) => {
      cleanupSignals();
      if (typeof code === "number") {
        resolvePromise(code);
        return;
      }
      if (signal === "SIGINT") {
        resolvePromise(130);
        return;
      }
      if (signal === "SIGTERM") {
        resolvePromise(143);
        return;
      }
      resolvePromise(1);
    });
  });
}

/**
 * @param {string} venvDir
 * @param {string} versionDirName
 */
async function removeVenvDirConfined(venvDir, versionDirName) {
  try {
    const existingVenv = await lstat(venvDir);
    if (existingVenv.isSymbolicLink()) {
      throw new Error(`Refusing symbolic link at runtime path: ${versionDirName}`);
    }
    await rm(venvDir, { recursive: true, force: true });
  } catch (err) {
    if (errorCode(err) !== "ENOENT") {
      throw err;
    }
  }
}

/**
 * @param {{
 *   python: SuitablePython,
 *   homeDir: string,
 *   runtimeDirSegments: readonly string[],
 *   runtimeRoot: string,
 *   versionDirName: string,
 *   venvDir: string,
 *   venvPython: string,
 *   requirementsPath: string,
 *   stagedWheelPath: string,
 *   bootstrapEnv: Record<string, string>,
 *   platform: string,
 *   getuid: (() => number) | undefined,
 *   pipTimeoutMs: number,
 *   sanityTimeoutMs: number,
 *   spawnImpl?: typeof spawn,
 * }} params
 */
async function installRuntimeIntoVenv(params) {
  const {
    python,
    homeDir,
    runtimeDirSegments,
    runtimeRoot,
    versionDirName,
    venvDir,
    venvPython,
    requirementsPath,
    stagedWheelPath,
    bootstrapEnv,
    platform,
    getuid,
    pipTimeoutMs,
    sanityTimeoutMs,
    spawnImpl,
  } = params;

  await ensureConfinedDir(homeDir, [...runtimeDirSegments, versionDirName], {
    create: true,
    platform,
    getuid,
  });
  if (platform !== "win32") {
    await chmod(venvDir, 0o700);
  }

  const venvRes = await runCapturedProcess(
    python.command,
    [...python.prefixArgs, "-P", "-m", "venv", venvDir],
    {
      cwd: runtimeRoot,
      env: bootstrapEnv,
      timeoutMs: pipTimeoutMs,
      spawnImpl,
    },
  );
  if (venvRes.timedOut || venvRes.code !== 0) {
    throw new Error(
      `Failed to create Python virtual environment: ${(venvRes.stderr || venvRes.stdout).trim() || `exit ${venvRes.code}`}`,
    );
  }

  if (platform !== "win32") {
    await chmod(venvDir, 0o700);
    const postVenvSt = await lstat(venvDir);
    if (
      postVenvSt.isSymbolicLink() ||
      !postVenvSt.isDirectory() ||
      (typeof getuid === "function" && postVenvSt.uid !== getuid()) ||
      (postVenvSt.mode & 0o022) !== 0
    ) {
      throw new Error("Created runtime virtual environment failed permission/confinement check.");
    }
  }

  const depsRes = await runCapturedProcess(
    venvPython,
    [
      "-P",
      "-m",
      "pip",
      "install",
      "--require-hashes",
      "--only-binary=:all:",
      "-r",
      requirementsPath,
    ],
    {
      cwd: runtimeRoot,
      env: bootstrapEnv,
      timeoutMs: pipTimeoutMs,
      spawnImpl,
    },
  );
  if (depsRes.timedOut || depsRes.code !== 0) {
    throw new Error(
      `Failed to install pinned runtime dependencies: ${(depsRes.stderr || depsRes.stdout).trim() || `exit ${depsRes.code}`}`,
    );
  }

  const wheelRes = await runCapturedProcess(
    venvPython,
    [
      "-P",
      "-m",
      "pip",
      "install",
      "--no-deps",
      "--no-build-isolation",
      "--only-binary=:all:",
      stagedWheelPath,
    ],
    {
      cwd: runtimeRoot,
      env: bootstrapEnv,
      timeoutMs: pipTimeoutMs,
      spawnImpl,
    },
  );
  if (wheelRes.timedOut || wheelRes.code !== 0) {
    throw new Error(
      `Failed to install Essay Writer wheel: ${(wheelRes.stderr || wheelRes.stdout).trim() || `exit ${wheelRes.code}`}`,
    );
  }

  const sanityRes = await runCapturedProcess(
    venvPython,
    ["-P", "-c", SANITY_IMPORT_CODE],
    {
      cwd: runtimeRoot,
      env: bootstrapEnv,
      timeoutMs: sanityTimeoutMs,
      spawnImpl,
    },
  );
  if (sanityRes.timedOut || sanityRes.code !== 0) {
    throw new Error(
      `Installed Essay Writer runtime failed import check: ${(sanityRes.stderr || sanityRes.stdout).trim() || `exit ${sanityRes.code}`}`,
    );
  }
}

/**
 * Best-effort, cold-bootstrap-only fail-soft pre-fetch and SHA-256 verification of the
 * pinned `camp-cite-cli` binary (bounded by a 60s default timeout). Invoked only inside
 * the cold bootstrap path after the verified venv is created—never on the fast path.
 * Captures child output to pipes, logs a plain-English warning to stderr/bootstrap.log
 * if offline, timed out, or unsupported, and never writes to stdout or blocks startup.
 *
 * @param {string} venvPython
 * @param {string} runtimeRoot
 * @param {Record<string, string>} bootstrapEnv
 * @param {{
 *   platform?: string,
 *   getuid?: (() => number) | undefined,
 *   spawnImpl?: typeof spawn,
 *   stderrWrite?: (s: string) => void,
 *   timeoutMs?: number,
 * }} [options]
 * @returns {Promise<{ ok: boolean, status: string, message: string }>}
 */
export async function prefetchCampCiteCli(venvPython, runtimeRoot, bootstrapEnv, options = {}) {
  const platform = options.platform ?? process.platform;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  const timeoutMs = options.timeoutMs ?? CAMP_CITE_PREFETCH_TIMEOUT_MS;
  try {
    const res = await runCapturedProcess(venvPython, ["-P", "-c", CAMP_CITE_PREFETCH_CODE], {
      cwd: runtimeRoot,
      env: bootstrapEnv,
      timeoutMs,
      spawnImpl: options.spawnImpl,
    });
    if (res.timedOut || res.code !== 0) {
      const detail = res.timedOut
        ? `timed out after ${Math.round(timeoutMs / 1000)}s`
        : (res.stderr || res.stdout).trim() || `exit ${res.code}`;
      const message = `Warning: could not pre-fetch camp-cite-cli (${detail}). Startup will continue.`;
      await logBootstrap(runtimeRoot, message, {
        platform,
        getuid,
        stderrWrite: options.stderrWrite,
      });
      return { ok: false, status: "warning", message };
    }
    const lastLine = res.stdout
      .trim()
      .split(/\r?\n/)
      .filter((line) => line.trim().length > 0)
      .pop();
    if (!lastLine) {
      return { ok: true, status: "verified", message: "camp-cite-cli pre-fetch completed." };
    }
    /** @type {unknown} */
    const parsed = JSON.parse(lastLine);
    if (isPlainObject(parsed)) {
      const ok = parsed.ok === true;
      const status = typeof parsed.status === "string" ? parsed.status : ok ? "verified" : "warning";
      const message =
        typeof parsed.message === "string" && parsed.message.trim()
          ? parsed.message.trim()
          : ok
            ? "camp-cite-cli verified."
            : "camp-cite-cli could not be verified.";
      if (!ok) {
        await logBootstrap(runtimeRoot, `Warning: ${message}`, {
          platform,
          getuid,
          stderrWrite: options.stderrWrite,
        });
      }
      return { ok, status, message };
    }
    return { ok: false, status: "warning", message: "Unexpected camp-cite-cli pre-fetch output." };
  } catch (err) {
    const message = `Warning: camp-cite-cli pre-fetch skipped (${errorMessage(err)}). Startup will continue.`;
    await logBootstrap(runtimeRoot, message, {
      platform,
      getuid,
      stderrWrite: options.stderrWrite,
    });
    return { ok: false, status: "warning", message };
  }
}

/**
 * @typedef {{
 *   pkgRoot?: string,
 *   homeDir?: string,
 *   platform?: string,
 *   arch?: string,
 *   execPath?: string,
 *   env?: Record<string, string | undefined>,
 *   tempDir?: string,
 *   getuid?: (() => number) | undefined,
 *   runtimeDirSegments?: readonly string[],
 *   versionDirName?: string,
 *   preserveDirNames?: Iterable<string>,
 *   fetchImpl?: typeof fetch,
 *   spawnImpl?: typeof spawn,
 *   nowFn?: () => number,
 *   sleepFn?: (ms: number) => Promise<void>,
 *   killFn?: (pid: number, signal?: number | string) => boolean,
 *   stderrWrite?: (s: string) => void,
 *   maxWheelBytes?: number,
 *   downloadTimeoutMs?: number,
 *   pipTimeoutMs?: number,
 *   probeTimeoutMs?: number,
 *   sanityTimeoutMs?: number,
 *   lockWaitTimeoutMs?: number,
 *   lockPollIntervalMs?: number,
 *   errorTtlMs?: number,
 *   codesignCheck?: CodesignCheckFn,
 *   linuxLibDir?: string,
 *   detectMusl?: () => Promise<boolean> | boolean,
 *   findPythonImpl?: typeof findSuitablePython,
 *   provisionPythonImpl?: typeof provisionPrivatePythonWithUv,
 * }} InstallRuntimeOptions
 */

/**
 * @typedef {{
 *   runtimeRoot: string,
 *   venvDir: string,
 *   venvPython: string,
 *   executable: string,
 *   version: string,
 *   versionDirName: string,
 *   installed: boolean,
 * }} InstallRuntimeResult
 */

/**
 * Provision or reuse a verified Essay Writer Python runtime virtualenv without
 * launching an MCP server.
 *
 * @param {InstallRuntimeOptions} [options]
 * @returns {Promise<InstallRuntimeResult>}
 */
export async function installRuntimeOnly(options = {}) {
  const platform = options.platform ?? process.platform;
  const arch = options.arch ?? process.arch;
  const homeDir = options.homeDir ?? homedir();
  const env = options.env ?? process.env;
  const execPath = options.execPath ?? process.execPath;
  const getuid = options.getuid !== undefined ? options.getuid : process.getuid;
  const nowFn = options.nowFn || (() => Date.now());
  const pipTimeoutMs = options.pipTimeoutMs ?? PIP_TIMEOUT_MS;

  const pkgRoot = options.pkgRoot ?? resolve(dirname(fileURLToPath(import.meta.url)), "..");

  checkSupportedPlatform(platform, arch);
  const runtimeDirSegments = resolveRuntimeDirSegments(options.runtimeDirSegments);
  const requestedVersionDirName =
    options.versionDirName !== undefined
      ? assertValidVersionDirName(options.versionDirName)
      : undefined;
  const preserveDirNames = resolvePreserveDirNames(options.preserveDirNames);

  const manifestPath = join(pkgRoot, "runtime-manifest.json");
  const requirementsPath = join(pkgRoot, "requirements-runtime.txt");
  /** @type {unknown} */
  let rawManifest;
  try {
    rawManifest = JSON.parse(await readFile(manifestPath, "utf8"));
  } catch (err) {
    throw new Error(`Failed to read runtime-manifest.json: ${errorMessage(err)}`);
  }
  const manifest = validateRuntimeManifest(rawManifest);
  const versionDirName = requestedVersionDirName ?? assertValidVersionDirName(`v${manifest.version}`);

  /** @type {Uint8Array} */
  let requirementsBytes;
  try {
    requirementsBytes = await readFile(requirementsPath);
  } catch (err) {
    throw new Error(`Failed to read requirements-runtime.txt: ${errorMessage(err)}`);
  }
  const requirementsSha256 = sha256Hex(requirementsBytes);

  const runtimeRoot = await ensureConfinedDir(homeDir, runtimeDirSegments, {
    create: true,
    platform,
    getuid,
  });

  const venvDir = join(runtimeRoot, versionDirName);
  const executable = getVenvConsoleScriptPath(venvDir, platform);
  const expectedReady = {
    version: manifest.version,
    wheel_sha256: manifest.wheel_sha256,
    requirements_sha256: requirementsSha256,
  };

  const fastCheck = await checkVenvReady(venvDir, manifest, requirementsSha256, {
    platform,
    getuid,
  });
  if (fastCheck.ready && fastCheck.venvPython) {
    return {
      runtimeRoot,
      venvDir,
      venvPython: fastCheck.venvPython,
      executable,
      version: manifest.version,
      versionDirName,
      installed: false,
    };
  }

  const lockOutcome = await acquireInstallLock(runtimeRoot, {
    expected: expectedReady,
    checkReady: () =>
      checkVenvReady(venvDir, manifest, requirementsSha256, { platform, getuid }),
    nowFn,
    sleepFn: options.sleepFn,
    killFn: options.killFn,
    platform,
    getuid,
    waitTimeoutMs: options.lockWaitTimeoutMs,
    pollIntervalMs: options.lockPollIntervalMs,
    errorTtlMs: options.errorTtlMs,
    runtimeDirSegments,
  });

  if (lockOutcome.status === "ready") {
    return {
      runtimeRoot,
      venvDir,
      venvPython: lockOutcome.venvPython,
      executable,
      version: manifest.version,
      versionDirName,
      installed: false,
    };
  }

  let venvPython = getVenvPythonPath(venvDir, platform);
  let installed = false;
  const stagingName = `.staging-${process.pid}-${randomBytes(6).toString("hex")}`;
  /** @type {string | null} */
  let stagingDir = null;

  try {
    const lockedCheck = await checkVenvReady(venvDir, manifest, requirementsSha256, {
      platform,
      getuid,
    });
    if (lockedCheck.ready && lockedCheck.venvPython) {
      venvPython = lockedCheck.venvPython;
    } else {
      await unlink(join(runtimeRoot, ".install-error.json")).catch(() => {});

      await cleanupOrphanedStagingDirs(runtimeRoot, {
        activeStagingName: stagingName,
        nowFn,
        killFn: options.killFn,
      });

      await logBootstrap(
        runtimeRoot,
        `Bootstrapping Essay Writer runtime v${manifest.version}...`,
        { platform, getuid, stderrWrite: options.stderrWrite },
      );

      await removeVenvDirConfined(venvDir, versionDirName);

      const findPy = options.findPythonImpl || findSuitablePython;
      const provisionPy = options.provisionPythonImpl || provisionPrivatePythonWithUv;
      const preferPrivatePython = options.findPythonImpl
        ? false
        : await canAutoProvisionPrivatePython({
            platform,
            arch,
            env,
            cwd: runtimeRoot,
            spawnImpl: options.spawnImpl,
            probeTimeoutMs: options.probeTimeoutMs,
            linuxLibDir: options.linuxLibDir,
            detectMusl: options.detectMusl,
          });
      const provisionManagedPython = () =>
        provisionPy({
          platform,
          arch,
          homeDir,
          runtimeRoot,
          runtimeDirSegments,
          cwd: runtimeRoot,
          env,
          getuid,
          fetchImpl: options.fetchImpl,
          spawnImpl: options.spawnImpl,
          downloadTimeoutMs: options.downloadTimeoutMs,
          pipTimeoutMs,
          probeTimeoutMs: options.probeTimeoutMs,
          codesignCheck: options.codesignCheck,
          linuxLibDir: options.linuxLibDir,
          detectMusl: options.detectMusl,
          stderrWrite: options.stderrWrite,
        });
      /** @type {SuitablePython} */
      let python;
      try {
        python = await findPy({
          platform,
          arch,
          homeDir,
          runtimeDirSegments,
          execPath,
          cwd: runtimeRoot,
          env,
          tempDir: options.tempDir,
          getuid,
          spawnImpl: options.spawnImpl,
          probeTimeoutMs: options.probeTimeoutMs,
          codesignCheck: options.codesignCheck,
          includeSystem: !preferPrivatePython,
        });
      } catch (findErr) {
        await logBootstrap(
          runtimeRoot,
          `No compatible bundled or private Python 3.12+ found (${errorMessage(findErr)}). ` +
            `Provisioning private Python 3.12 via pinned uv ${UV_VERSION}...`,
          { platform, getuid, stderrWrite: options.stderrWrite },
        );
        python = await provisionManagedPython();
      }

      stagingDir = await ensureConfinedDir(
        homeDir,
        [...runtimeDirSegments, stagingName],
        { create: true, platform, getuid },
      );

      const stagedWheelPath = await downloadVerifiedWheel(
        manifest.wheel_url,
        manifest.wheel_sha256,
        stagingDir,
        manifest.wheel_filename,
        {
          fetchImpl: options.fetchImpl,
          maxBytes: options.maxWheelBytes,
          timeoutMs: options.downloadTimeoutMs,
          platform,
        },
      );

      const bootstrapEnv = buildBootstrapEnv(env, platform);
      const sanityTimeoutMs = options.sanityTimeoutMs ?? SANITY_IMPORT_TIMEOUT_MS;
      const runInstall = (/** @type {SuitablePython} */ selectedPython) =>
        installRuntimeIntoVenv({
          python: selectedPython,
          homeDir,
          runtimeDirSegments,
          runtimeRoot,
          versionDirName,
          venvDir,
          venvPython,
          requirementsPath,
          stagedWheelPath,
          bootstrapEnv,
          platform,
          getuid,
          pipTimeoutMs,
          sanityTimeoutMs,
          spawnImpl: options.spawnImpl,
        });

      try {
        await runInstall(python);
      } catch (installErr) {
        if (python.source === "managed") {
          throw installErr;
        }
        await removeVenvDirConfined(venvDir, versionDirName);
        await logBootstrap(
          runtimeRoot,
          `Runtime bootstrap with ${python.source} Python (${python.executable}) failed (${errorMessage(installErr)}). ` +
            `Provisioning private Python 3.12 via pinned uv ${UV_VERSION}...`,
          { platform, getuid, stderrWrite: options.stderrWrite },
        );
        /** @type {SuitablePython} */
        let fallbackPython;
        try {
          fallbackPython = await provisionManagedPython();
        } catch (fallbackErr) {
          throw new Error(
            `Runtime bootstrap failed with ${python.source} Python (${errorMessage(installErr)}), ` +
              `and automatic private Python 3.12 fallback also failed (${errorMessage(fallbackErr)}).`,
          );
        }
        const initialSource = python.source;
        python = fallbackPython;
        try {
          await runInstall(python);
        } catch (fallbackInstallErr) {
          throw new Error(
            `Runtime bootstrap failed with ${initialSource} Python (${errorMessage(installErr)}), ` +
              `and retry with private Python 3.12 also failed (${errorMessage(fallbackInstallErr)}).`,
          );
        }
      }

      await prefetchCampCiteCli(venvPython, runtimeRoot, bootstrapEnv, {
        platform,
        getuid,
        spawnImpl: options.spawnImpl,
        stderrWrite: options.stderrWrite,
      });

      const readyPayload = {
        version: manifest.version,
        wheel_sha256: manifest.wheel_sha256,
        requirements_sha256: requirementsSha256,
        python_executable: python.executable,
        python_version: python.version.join("."),
      };
      await writePrivateAtomic(
        venvDir,
        ".ready",
        JSON.stringify(readyPayload, null, 2) + "\n",
        platform,
      );

      await logBootstrap(
        runtimeRoot,
        `Essay Writer runtime v${manifest.version} is ready.`,
        { platform, getuid, stderrWrite: options.stderrWrite },
      );

      await cleanupOldRuntimeVersions(runtimeRoot, versionDirName, {
        activeStagingName: stagingName,
        preserveDirNames,
        nowFn,
        killFn: options.killFn,
      });
      installed = true;
    }
  } catch (err) {
    const msg = errorMessage(err);
    await logBootstrap(runtimeRoot, `Bootstrap failed: ${msg}`, {
      platform,
      getuid,
      stderrWrite: options.stderrWrite,
    });
    await writeInstallError(
      runtimeRoot,
      {
        message: msg,
        failedAtMs: nowFn(),
        version: manifest.version,
        wheel_sha256: manifest.wheel_sha256,
        requirements_sha256: requirementsSha256,
      },
      platform,
    ).catch(() => {});
    throw err;
  } finally {
    if (stagingDir) {
      await rm(stagingDir, { recursive: true, force: true }).catch(() => {});
    }
    await lockOutcome.release();
  }

  return {
    runtimeRoot,
    venvDir,
    venvPython,
    executable,
    version: manifest.version,
    versionDirName,
    installed,
  };
}

/**
 * Full verified bootstrap-and-launch workflow.
 * Supports dependency injection for deterministic hermetic tests without weakening any guard.
 *
 * @param {InstallRuntimeOptions & { argv?: readonly string[] }} [options]
 * @returns {Promise<number>}
 */
export async function bootstrapAndLaunch(options = {}) {
  const argv = options.argv ?? process.argv.slice(2);
  const platform = options.platform ?? process.platform;
  const env = options.env ?? process.env;

  const mcpArgs = parseLauncherArgs(argv);
  const runtime = await installRuntimeOnly(options);

  return launchMcpServer(runtime.venvPython, mcpArgs, {
    env,
    platform,
    spawnImpl: options.spawnImpl,
  });
}

/**
 * Direct-execution CLI entrypoint.
 */
export async function main() {
  try {
    const code = await bootstrapAndLaunch();
    process.exit(code);
  } catch (err) {
    process.stderr.write(`[dsh-essay-writer] ${errorMessage(err)}\n`);
    process.exit(1);
  }
}

/**
 * Check whether this module is the direct CLI entrypoint (symlink-safe).
 *
 * @returns {boolean}
 */
function isDirectExecution() {
  const entry = process.argv[1];
  if (!entry) {
    return false;
  }
  try {
    const selfPath = realpathSync(fileURLToPath(import.meta.url));
    const entryPath = realpathSync(resolve(entry));
    return selfPath === entryPath;
  } catch {
    return false;
  }
}

if (isDirectExecution()) {
  void main();
}
