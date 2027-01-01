import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { EventEmitter } from "node:events";
import {
  chmod,
  link,
  lstat,
  mkdir,
  mkdtemp,
  readFile,
  rm,
  stat,
  symlink,
  utimes,
  writeFile,
} from "node:fs/promises";
import { tmpdir } from "node:os";
import path from "node:path";
import test from "node:test";
import { fileURLToPath } from "node:url";

import * as launcher from "../src/essay_writer/install/dsh_plugin/assets/launcher.mjs";

const REPO_ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const LAUNCHER_PATH = path.join(
  REPO_ROOT,
  "src/essay_writer/install/dsh_plugin/assets/launcher.mjs",
);

const SYNTHETIC_VERSION = "1.2.3";
const SYNTHETIC_WHEEL_BYTES = new TextEncoder().encode("PK\x03\x04fake-essay-writer-wheel-1.2.3");
const SYNTHETIC_WHEEL_SHA256 = launcher.sha256Hex(SYNTHETIC_WHEEL_BYTES);
const SYNTHETIC_WHEEL_FILENAME = `essay_writer-${SYNTHETIC_VERSION}-py3-none-any.whl`;
const SYNTHETIC_WHEEL_URL = `https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v${SYNTHETIC_VERSION}/${SYNTHETIC_WHEEL_FILENAME}`;

function makeValidManifest(overrides = {}) {
  return {
    version: SYNTHETIC_VERSION,
    wheel_filename: SYNTHETIC_WHEEL_FILENAME,
    wheel_sha256: SYNTHETIC_WHEEL_SHA256,
    wheel_url: SYNTHETIC_WHEEL_URL,
    ...overrides,
  };
}

/**
 * Create a minimal fake ChildProcess EventEmitter for dependency-injected spawn tests.
 */
function makeFakeChild({ code = 0, signal = null, stdout = "", stderr = "", delayMs = 0, error = null } = {}) {
  const child = new EventEmitter();
  child.stdout = new EventEmitter();
  child.stderr = new EventEmitter();
  child.killed = false;
  child.killSignals = [];
  child.kill = (sig) => {
    child.killed = true;
    child.killSignals.push(sig);
    return true;
  };

  setTimeout(() => {
    if (error) {
      child.emit("error", error);
      return;
    }
    if (stdout) {
      child.stdout.emit("data", new TextEncoder().encode(stdout));
    }
    if (stderr) {
      child.stderr.emit("data", new TextEncoder().encode(stderr));
    }
    child.emit("close", code, signal);
  }, delayMs);

  return child;
}

/**
 * Create a package root directory with `runtime-manifest.json` and `requirements-runtime.txt`.
 */
async function createFakePkgRoot(dir, { manifest = makeValidManifest(), requirements = "mcp==2.3.0 --hash=sha256:" + "a".repeat(64) + "\n" } = {}) {
  const pkgRoot = path.join(dir, "pkg");
  await mkdir(pkgRoot, { recursive: true });
  await writeFile(path.join(pkgRoot, "runtime-manifest.json"), JSON.stringify(manifest, null, 2) + "\n", "utf8");
  await writeFile(path.join(pkgRoot, "requirements-runtime.txt"), requirements, "utf8");
  return pkgRoot;
}

test("parseLauncherArgs allows only [] and ['--reviewer'] and rejects all other arguments", () => {
  assert.deepEqual(launcher.parseLauncherArgs([]), []);
  assert.deepEqual(launcher.parseLauncherArgs(["--reviewer"]), ["--reviewer"]);

  for (const bad of [
    ["--help"],
    ["--version"],
    ["--update"],
    ["--reviewer", "--extra"],
    ["-c", "import os"],
    ["--attach-dsh"],
  ]) {
    assert.throws(() => launcher.parseLauncherArgs(bad), /Unsupported launcher arguments/);
  }
});

test("checkSupportedPlatform fails fast on darwin/x64 and win32/ia32 and accepts supported targets", () => {
  assert.throws(
    () => launcher.checkSupportedPlatform("darwin", "x64"),
    (err) => /darwin\/x64/.test(err.message) && !/--attach-dsh/.test(err.message),
  );
  assert.throws(() => launcher.checkSupportedPlatform("win32", "ia32"), /win32\/ia32/);

  for (const [plat, arch] of [
    ["darwin", "arm64"],
    ["linux", "x64"],
    ["linux", "arm64"],
    ["win32", "x64"],
    ["win32", "arm64"],
  ]) {
    assert.doesNotThrow(() => launcher.checkSupportedPlatform(plat, arch));
  }
});

test("direct CLI invocation rejects unexpected arguments with non-zero exit and zero stdout", () => {
  const res = spawnSync(process.execPath, [LAUNCHER_PATH, "--unexpected-flag"], {
    encoding: "utf8",
  });
  assert.notEqual(res.status, 0);
  assert.equal(res.stdout, "", "launcher must never write to stdout on error");
  assert.match(res.stderr, /Unsupported launcher arguments/);
});

test("validateRuntimeManifest enforces strict schema, version, filename, sha256, and GitHub URL rules", () => {
  const ok = launcher.validateRuntimeManifest(makeValidManifest());
  assert.equal(ok.version, SYNTHETIC_VERSION);
  assert.equal(ok.wheel_filename, SYNTHETIC_WHEEL_FILENAME);
  assert.equal(ok.wheel_sha256, SYNTHETIC_WHEEL_SHA256);
  assert.equal(ok.wheel_url, SYNTHETIC_WHEEL_URL);

  // Prerelease SemVer is permitted.
  const pre = launcher.validateRuntimeManifest({
    version: "1.2.3-rc.1",
    wheel_filename: "essay_writer-1.2.3rc1-py3-none-any.whl",
    wheel_sha256: "b".repeat(64),
    wheel_url:
      "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3-rc.1/essay_writer-1.2.3rc1-py3-none-any.whl",
  });
  assert.equal(pre.version, "1.2.3-rc.1");

  const badManifests = [
    null,
    [],
    makeValidManifest({ version: "../1.2.3" }),
    makeValidManifest({ version: "1.2.3..4" }),
    makeValidManifest({ version: "v1.2.3" }),
    makeValidManifest({ wheel_filename: "../essay_writer-1.2.3-py3-none-any.whl" }),
    makeValidManifest({ wheel_filename: "other_pkg-1.2.3-py3-none-any.whl" }),
    makeValidManifest({ wheel_filename: "essay_writer-1.2.3.tar.gz" }),
    makeValidManifest({ wheel_sha256: "A".repeat(64) }),
    makeValidManifest({ wheel_sha256: "a".repeat(63) }),
    makeValidManifest({ wheel_sha256: "z".repeat(64) }),
    makeValidManifest({
      wheel_url: `http://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/${SYNTHETIC_WHEEL_FILENAME}`,
    }),
    makeValidManifest({
      wheel_url: `https://github.com/other-org/essay-writer/releases/download/v1.2.3/${SYNTHETIC_WHEEL_FILENAME}`,
    }),
    makeValidManifest({
      wheel_url: `https://objects.githubusercontent.com/${SYNTHETIC_WHEEL_FILENAME}`,
    }),
    makeValidManifest({
      wheel_url: `${SYNTHETIC_WHEEL_URL}?evil=/${SYNTHETIC_WHEEL_FILENAME}`,
    }),
    makeValidManifest({
      wheel_url: `${SYNTHETIC_WHEEL_URL}#/${SYNTHETIC_WHEEL_FILENAME}`,
    }),
    makeValidManifest({
      wheel_url:
        "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/different.whl",
    }),
  ];

  for (const bad of badManifests) {
    assert.throws(() => launcher.validateRuntimeManifest(bad));
  }
});

test("validateWheelAssetUrl enforces I16 HTTPS/port-443/no-userinfo/allowlist/path-traversal rules", () => {
  assert.equal(launcher.validateWheelAssetUrl(SYNTHETIC_WHEEL_URL), SYNTHETIC_WHEEL_URL);
  assert.equal(
    launcher.validateWheelAssetUrl("https://github.com:443/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl"),
    "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl",
  );
  assert.equal(
    launcher.validateWheelAssetUrl("https://release-assets.githubusercontent.com/github-production-release-asset/123?sig=ok"),
    "https://release-assets.githubusercontent.com/github-production-release-asset/123?sig=ok",
  );
  assert.equal(
    launcher.validateWheelAssetUrl("https://objects.githubusercontent.com/asset/123"),
    "https://objects.githubusercontent.com/asset/123",
  );

  const rejected = [
    "http://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl",
    "https://github.com:8443/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl",
    ["https://user:pass", "github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl"].join("@"),
    ["https://", "github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl"].join("@"),
    "https://evil.example.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a.whl",
    "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/../../other/a.whl",
    "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/%2e%2e/%2e%2e/other/a.whl",
    "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/%ZZ",
    "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a%5Cb.whl",
    "https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v1.2.3/a\nb.whl",
    "file:///etc/passwd",
  ];
  for (const url of rejected) {
    assert.throws(() => launcher.validateWheelAssetUrl(url), `expected rejection for ${url}`);
  }
});

test("ensureConfinedDir creates 0o700 dirs, rejects symlinks, wrong uid, and group/world-writable dirs", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-confine-"));
  try {
    const home = path.join(dir, "home");
    await mkdir(home, { mode: 0o700 });

    const runtimeRoot = await launcher.ensureConfinedDir(home, [".essay-writer", "dsh-runtime"]);
    assert.equal(runtimeRoot, path.join(home, ".essay-writer", "dsh-runtime"));
    if (process.platform !== "win32") {
      const st = await lstat(runtimeRoot);
      assert.equal(st.mode & 0o777, 0o700);
    }

    // Traversal segments rejected.
    await assert.rejects(
      () => launcher.ensureConfinedDir(home, [".essay-writer", "..", "escape"]),
      /Unsafe runtime path segment/,
    );

    // Symlink at `.essay-writer` rejected.
    const homeSym1 = path.join(dir, "home-sym1");
    const outside = path.join(dir, "outside");
    await mkdir(homeSym1, { mode: 0o700 });
    await mkdir(outside, { mode: 0o700 });
    await symlink(outside, path.join(homeSym1, ".essay-writer"));
    await assert.rejects(
      () => launcher.ensureConfinedDir(homeSym1, [".essay-writer", "dsh-runtime"]),
      /symbolic link/,
    );

    // Symlink at `dsh-runtime` rejected.
    const homeSym2 = path.join(dir, "home-sym2");
    await mkdir(path.join(homeSym2, ".essay-writer"), { recursive: true, mode: 0o700 });
    await symlink(outside, path.join(homeSym2, ".essay-writer", "dsh-runtime"));
    await assert.rejects(
      () => launcher.ensureConfinedDir(homeSym2, [".essay-writer", "dsh-runtime"]),
      /symbolic link/,
    );

    if (process.platform !== "win32") {
      // Group/world-writable directory rejected.
      const homePerm = path.join(dir, "home-perm");
      const badDir = path.join(homePerm, ".essay-writer");
      await mkdir(homePerm, { mode: 0o700 });
      await mkdir(badDir, { mode: 0o700 });
      await chmod(badDir, 0o777);
      try {
        await assert.rejects(
          () => launcher.ensureConfinedDir(homePerm, [".essay-writer", "dsh-runtime"]),
          /group- or world-writable/,
        );
      } finally {
        await chmod(badDir, 0o700);
      }

      // Wrong uid rejected.
      await assert.rejects(
        () =>
          launcher.ensureConfinedDir(home, [".essay-writer", "dsh-runtime"], {
            getuid: () => (typeof process.getuid === "function" ? process.getuid() + 1 : 99999),
          }),
        /not owned by current user/,
      );
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("acquireInstallLock handles dead-PID recovery, live-PID EPERM protection, 15m stale backstop, transient 0-byte reads, and sibling fast-fail", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-lock-"));
  try {
    const runtimeRoot = path.join(dir, "dsh-runtime");
    await mkdir(runtimeRoot, { mode: 0o700 });
    const lockPath = path.join(runtimeRoot, ".install.lock");
    const expected = {
      version: SYNTHETIC_VERSION,
      wheel_sha256: SYNTHETIC_WHEEL_SHA256,
      requirements_sha256: "c".repeat(64),
    };

    let now = 1_000_000;
    await writeFile(
      lockPath,
      JSON.stringify({ pid: 999999, startedAtMs: now - 1000, nonce: "dead-nonce" }) + "\n",
      "utf8",
    );
    const deadKill = () => {
      const err = new Error("No such process");
      /** @type {any} */ (err).code = "ESRCH";
      throw err;
    };
    const acquired1 = await launcher.acquireInstallLock(runtimeRoot, {
      expected,
      checkReady: async () => ({ ready: false }),
      nowFn: () => now,
      killFn: deadKill,
      sleepFn: async () => {},
    });
    assert.equal(acquired1.status, "acquired");
    if (acquired1.status === "acquired") {
      await acquired1.release();
    }
    await assert.rejects(() => lstat(lockPath), { code: "ENOENT" });

    await writeFile(
      lockPath,
      JSON.stringify({ pid: 4242, startedAtMs: now - 1000, nonce: "live-nonce" }) + "\n",
      "utf8",
    );
    const epermKill = () => {
      const err = new Error("Operation not permitted");
      /** @type {any} */ (err).code = "EPERM";
      throw err;
    };
    let polls = 0;
    const waitedReady = await launcher.acquireInstallLock(runtimeRoot, {
      expected,
      checkReady: async () => {
        polls += 1;
        if (polls >= 3) {
          return { ready: true, venvPython: "/opt/student/v1.2.3/bin/python" };
        }
        return { ready: false };
      },
      nowFn: () => now,
      killFn: epermKill,
      sleepFn: async () => {
        now += 100;
      },
    });
    assert.equal(waitedReady.status, "ready");
    if (waitedReady.status === "ready") {
      assert.equal(waitedReady.venvPython, "/opt/student/v1.2.3/bin/python");
    }

    const oldStart = now - launcher.LOCK_STALE_MS - 1;
    await writeFile(
      lockPath,
      JSON.stringify({ pid: 4242, startedAtMs: oldStart, nonce: "stale-nonce" }) + "\n",
      "utf8",
    );
    const acquiredStale = await launcher.acquireInstallLock(runtimeRoot, {
      expected,
      checkReady: async () => ({ ready: false }),
      nowFn: () => now,
      killFn: () => true,
      sleepFn: async () => {},
    });
    assert.equal(acquiredStale.status, "acquired");
    if (acquiredStale.status === "acquired") {
      await acquiredStale.release();
    }

    await writeFile(lockPath, "", "utf8");
    const freshTime = new Date(now);
    await utimes(lockPath, freshTime, freshTime);
    let zeroBytePolls = 0;
    const afterZeroByte = await launcher.acquireInstallLock(runtimeRoot, {
      expected,
      checkReady: async () => ({ ready: false }),
      nowFn: () => now,
      killFn: () => true,
      sleepFn: async () => {
        zeroBytePolls += 1;
        now += 100;
        if (zeroBytePolls === 2) {
          await rm(lockPath, { force: true });
        }
      },
    });
    assert.equal(zeroBytePolls, 2);
    assert.equal(afterZeroByte.status, "acquired");
    if (afterZeroByte.status === "acquired") {
      await afterZeroByte.release();
    }

    await writeFile(
      lockPath,
      JSON.stringify({ pid: 4242, startedAtMs: now - 500, nonce: "failing-holder" }) + "\n",
      "utf8",
    );
    await launcher.writeInstallError(runtimeRoot, {
      message: "Offline: wheel download failed (HTTP 503)",
      failedAtMs: now,
      ...expected,
    });
    await assert.rejects(
      () =>
        launcher.acquireInstallLock(runtimeRoot, {
          expected,
          checkReady: async () => ({ ready: false }),
          nowFn: () => now + 5_000,
          killFn: () => true,
          sleepFn: async () => {},
        }),
      /Offline: wheel download failed/,
    );

    await rm(lockPath, { force: true });
    const decoy = path.join(dir, "decoy-lock");
    await writeFile(decoy, "decoy", "utf8");
    await symlink(decoy, lockPath);
    await assert.rejects(
      () =>
        launcher.acquireInstallLock(runtimeRoot, {
          expected,
          checkReady: async () => ({ ready: false }),
          nowFn: () => now + 60_000,
          sleepFn: async () => {},
        }),
      /symbolic link/,
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("concurrent stale-lock recovery grants exclusivity to strictly one contender", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-race-"));
  try {
    const runtimeRoot = path.join(dir, "dsh-runtime");
    await mkdir(runtimeRoot, { mode: 0o700 });
    const lockPath = path.join(runtimeRoot, ".install.lock");
    const expected = {
      version: SYNTHETIC_VERSION,
      wheel_sha256: SYNTHETIC_WHEEL_SHA256,
      requirements_sha256: "d".repeat(64),
    };

    const deadPid = 888888;
    const livePids = new Set([101, 102]);
    const killFn = (pid) => {
      if (livePids.has(pid)) {
        return true;
      }
      const err = new Error("No such process");
      /** @type {any} */ (err).code = "ESRCH";
      throw err;
    };

    for (let round = 0; round < 5; round += 1) {
      await rm(lockPath, { force: true });
      await rm(`${lockPath}.recover`, { force: true });
      let readyCommitted = false;
      let activeHolders = 0;
      let maxConcurrentHolders = 0;
      const now = 2_000_000 + round * 1000;
      await writeFile(
        lockPath,
        JSON.stringify({ pid: deadPid, startedAtMs: now - 1000, nonce: `dead-${round}` }) + "\n",
        "utf8",
      );

      const runContender = async (pid) => {
        const res = await launcher.acquireInstallLock(runtimeRoot, {
          expected,
          checkReady: async () =>
            readyCommitted ? { ready: true, venvPython: "/opt/student/v1.2.3/bin/python" } : { ready: false },
          nowFn: () => now,
          killFn,
          pid,
          pollIntervalMs: 5,
          waitTimeoutMs: 5_000,
        });
        if (res.status === "acquired") {
          activeHolders += 1;
          maxConcurrentHolders = Math.max(maxConcurrentHolders, activeHolders);
          await new Promise((r) => setTimeout(r, 25));
          readyCommitted = true;
          activeHolders -= 1;
          await res.release();
        }
        return res.status;
      };

      const statuses = await Promise.all([runContender(101), runContender(102)]);
      assert.equal(maxConcurrentHolders, 1, `round ${round} must never allow overlapping lock holders`);
      assert.deepEqual(
        statuses.slice().sort(),
        ["acquired", "ready"],
        `round ${round} must yield strictly one acquired and one ready`,
      );
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("downloadVerifiedWheel enforces manual redirects, no auth/cookie headers, byte cap, timeout, non-200, and SHA-256", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-dl-"));
  try {
    /** @type {Array<{ url: string, init: any }>} */
    const requests = [];
    const okFetch = async (url, init) => {
      requests.push({ url: String(url), init });
      assert.equal(init.redirect, "manual");
      const headers = new Headers(init.headers);
      assert.equal(headers.has("authorization"), false);
      assert.equal(headers.has("cookie"), false);
      if (requests.length === 1) {
        return new Response(null, {
          status: 302,
          headers: {
            location: "https://objects.githubusercontent.com/release/wheel.whl?sig=ok",
          },
        });
      }
      return new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 });
    };

    const s1 = path.join(dir, "s1");
    await mkdir(s1, { mode: 0o700 });
    const wheelPath = await launcher.downloadVerifiedWheel(
      SYNTHETIC_WHEEL_URL,
      SYNTHETIC_WHEEL_SHA256,
      s1,
      SYNTHETIC_WHEEL_FILENAME,
      { fetchImpl: /** @type {any} */ (okFetch) },
    );
    assert.equal(requests.length, 2);
    assert.deepEqual(new Uint8Array(await readFile(wheelPath)), SYNTHETIC_WHEEL_BYTES);

    const s2 = path.join(dir, "s2");
    await mkdir(s2, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.downloadVerifiedWheel(
          SYNTHETIC_WHEEL_URL,
          SYNTHETIC_WHEEL_SHA256,
          s2,
          SYNTHETIC_WHEEL_FILENAME,
          {
            fetchImpl: /** @type {any} */ (async () =>
              new Response(null, {
                status: 302,
                headers: { location: "https://evil.example.com/wheel.whl" },
              })),
          },
        ),
      /host is not allowed/,
    );

    const s3 = path.join(dir, "s3");
    await mkdir(s3, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.downloadVerifiedWheel(
          SYNTHETIC_WHEEL_URL,
          SYNTHETIC_WHEEL_SHA256,
          s3,
          SYNTHETIC_WHEEL_FILENAME,
          {
            fetchImpl: /** @type {any} */ (async () =>
              new Response(null, {
                status: 302,
                headers: { location: "https://objects.githubusercontent.com/loop" },
              })),
          },
        ),
      /maximum redirect hops/,
    );

    const s4 = path.join(dir, "s4");
    await mkdir(s4, { mode: 0o700 });
    const bigStream = new ReadableStream({
      start(controller) {
        controller.enqueue(new Uint8Array(64));
        controller.enqueue(new Uint8Array(64));
        controller.close();
      },
    });
    await assert.rejects(
      () =>
        launcher.downloadVerifiedWheel(
          SYNTHETIC_WHEEL_URL,
          SYNTHETIC_WHEEL_SHA256,
          s4,
          SYNTHETIC_WHEEL_FILENAME,
          {
            maxBytes: 100,
            fetchImpl: /** @type {any} */ (async () => new Response(bigStream, { status: 200 })),
          },
        ),
      /exceeded maximum allowed size/,
    );
    await assert.rejects(() => lstat(path.join(s4, SYNTHETIC_WHEEL_FILENAME)), { code: "ENOENT" });

    const s5 = path.join(dir, "s5");
    await mkdir(s5, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.downloadVerifiedWheel(
          SYNTHETIC_WHEEL_URL,
          SYNTHETIC_WHEEL_SHA256,
          s5,
          SYNTHETIC_WHEEL_FILENAME,
          {
            fetchImpl: /** @type {any} */ (async () =>
              new Response(new TextEncoder().encode("tampered-wheel-bytes"), { status: 200 })),
          },
        ),
      /SHA-256 verification failed/,
    );
    await assert.rejects(() => lstat(path.join(s5, SYNTHETIC_WHEEL_FILENAME)), { code: "ENOENT" });

    const s6 = path.join(dir, "s6");
    await mkdir(s6, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.downloadVerifiedWheel(
          SYNTHETIC_WHEEL_URL,
          SYNTHETIC_WHEEL_SHA256,
          s6,
          SYNTHETIC_WHEEL_FILENAME,
          {
            fetchImpl: /** @type {any} */ (async () => new Response("Not Found", { status: 404 })),
          },
        ),
      /HTTP 404/,
    );

    const s7 = path.join(dir, "s7");
    await mkdir(s7, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.downloadVerifiedWheel(
          SYNTHETIC_WHEEL_URL,
          SYNTHETIC_WHEEL_SHA256,
          s7,
          SYNTHETIC_WHEEL_FILENAME,
          {
            timeoutMs: 30,
            fetchImpl: /** @type {any} */ ((_url, init) =>
              new Promise((_resolve, reject) => {
                init.signal.addEventListener("abort", () => reject(init.signal.reason || new Error("aborted")));
              })),
          },
        ),
      /timed out/,
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("findSuitablePython prefers DSH bundled Python (including intra-bundle symlinks) and skips Python 3.11 / broken stubs", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-py-"));
  try {
    const primaryRt = path.join(dir, "primary-rt");
    const pyBinDir = path.join(primaryRt, "dependencies", "python", "bin");
    await mkdir(pyBinDir, { recursive: true });
    const pyReal = path.join(pyBinDir, "python3.12");
    const pyLink = path.join(pyBinDir, "python3");
    await writeFile(pyReal, "#!/bin/sh\n", "utf8");
    await symlink("python3.12", pyLink);

    /** @type {Array<{ cmd: string, args: string[], opts: any }>} */
    const probed = [];
    const found = await launcher.findSuitablePython({
      platform: "darwin",
      homeDir: path.join(dir, "home"),
      execPath: path.join(dir, "app", "Electron"),
      env: {
        DSH_PRIMARY_RUNTIME: primaryRt,
        PYTHONPATH: "/evil/site",
        HTTPS_PROXY: "https://proxy.example.org:8080",
      },
      spawnImpl: /** @type {any} */ ((cmd, args, opts) => {
        probed.push({ cmd, args, opts });
        assert.equal(opts.shell, false);
        assert.equal(opts.windowsHide, true);
        assert.equal(opts.env.PYTHONPATH, undefined, "PYTHONPATH must be scrubbed");
        assert.equal(opts.env.HTTPS_PROXY, "https://proxy.example.org:8080", "proxy env must be preserved");
        if (cmd === pyLink) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 14], executable: pyReal }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });

    assert.equal(found.source, "dsh");
    assert.equal(found.command, pyLink);
    assert.deepEqual(found.version, [3, 12, 14]);
    assert.equal(probed.length, 2);
    assert.equal(probed[0].cmd, pyLink);
    assert.equal(probed[1].cmd, "/usr/bin/codesign");
    assert.deepEqual(probed[1].args, [
      "-dv",
      "--entitlements",
      ":-",
      await launcher.realpathOrSelf(pyReal),
    ]);

    // Fallback test: skip Python 3.11 & Store stub, pick first working 3.12+.
    const foundFallback = await launcher.findSuitablePython({
      platform: "win32",
      homeDir: path.join(dir, "home"),
      execPath: path.join(dir, "app", "node.exe"),
      env: {},
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (cmd === "py" && args[0] === "-3.15") {
          // Simulate Windows Store stub / missing version.
          return makeFakeChild({ code: 9009, stderr: "Python was not found" });
        }
        if (cmd === "py" && args[0] === "-3.14") {
          // Simulate too-old Python 3.11.
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 11, 9], executable: "C:\\Python311\\python.exe" }),
          });
        }
        if (cmd === "py" && args[0] === "-3.13") {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 13, 2], executable: "C:\\Python313\\python.exe" }),
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });
    assert.equal(foundFallback.source, "system");
    assert.equal(foundFallback.command, "py");
    assert.deepEqual(foundFallback.prefixArgs, ["-3.13"]);
    assert.deepEqual(foundFallback.version, [3, 13, 2]);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("bootstrapAndLaunch performs cold verified bootstrap with zero stdout, direct final-path venv, atomic .ready, fast-path reuse, and self-healing", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-e2e-"));
  try {
    const home = path.join(dir, "home");
    const pkgRoot = await createFakePkgRoot(dir);
    await mkdir(home, { mode: 0o700 });

    const runtimeRoot = path.join(home, ".essay-writer", "dsh-runtime");
    await mkdir(path.join(home, ".essay-writer"), { recursive: true, mode: 0o700 });
    await mkdir(runtimeRoot, { recursive: true, mode: 0o700 });
    const pyRoot = path.join(runtimeRoot, "python");
    const basePyDir = path.join(pyRoot, "cpython-3.12.14-macos-aarch64-none");
    const basePyHome = path.join(basePyDir, "bin");
    const basePy = path.join(basePyHome, "python3");
    await mkdir(pyRoot, { mode: 0o700 });
    await mkdir(basePyDir, { mode: 0o700 });
    await mkdir(basePyHome, { mode: 0o700 });
    await writeFile(basePy, "#!/bin/sh\n", { mode: 0o755 });
    const vOld0 = path.join(runtimeRoot, "v0.9.0");
    const vOld1 = path.join(runtimeRoot, "v1.0.0");
    const vOld2 = path.join(runtimeRoot, "v1.1.0");
    const vSym = path.join(runtimeRoot, "v1.0.5");
    const outsideTarget = path.join(dir, "outside-keep");
    await mkdir(vOld0, { mode: 0o700 });
    await mkdir(vOld1, { mode: 0o700 });
    await mkdir(vOld2, { mode: 0o700 });
    await mkdir(outsideTarget, { mode: 0o700 });
    await writeFile(path.join(outsideTarget, "keep.txt"), "safe", "utf8");
    await symlink(outsideTarget, vSym);
    await utimes(vOld0, new Date(5_000), new Date(5_000));
    await utimes(vOld1, new Date(10_000), new Date(10_000));
    await utimes(vOld2, new Date(20_000), new Date(20_000));

    /** @type {Array<{ cmd: string, args: string[], opts: any }>} */
    const spawnCalls = [];
    let fetchCount = 0;
    let stderrOutput = "";

    const fakeFetch = async (url) => {
      fetchCount += 1;
      assert.equal(String(url), SYNTHETIC_WHEEL_URL);
      return new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 });
    };

    const fakeSpawn = (cmd, args, opts) => {
      spawnCalls.push({ cmd, args: [...args], opts });
      assert.equal(opts.shell, false);
      assert.equal(opts.windowsHide, true);

      if (args.includes("-c") && args[args.length - 1].includes("ensurepip")) {
        assert.equal(opts.cwd, runtimeRoot, "Python probe must run in confined runtimeRoot");
        return makeFakeChild({
          code: 0,
          stdout: JSON.stringify({ version: [3, 12, 14], executable: basePy }) + "\n",
        });
      }
      if (args.includes("venv")) {
        const venvDir = args[args.length - 1];
        assert.equal(venvDir, path.join(runtimeRoot, `v${SYNTHETIC_VERSION}`));
        assert.equal(opts.cwd, runtimeRoot, "venv creation must run in confined runtimeRoot");
        assert.equal(args[0], "-P", "venv creation must run with -P");
        assert.deepEqual(opts.stdio, ["ignore", "pipe", "pipe"]);
        const venvBin = path.join(venvDir, "bin");
        const venvPy = path.join(venvBin, "python");
        const child = new EventEmitter();
        child.stdout = new EventEmitter();
        child.stderr = new EventEmitter();
        child.kill = () => true;
        mkdir(venvBin, { recursive: true })
          .then(() => (process.platform !== "win32" ? chmod(venvDir, 0o775) : Promise.resolve()))
          .then(() => symlink(basePy, venvPy))
          .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${basePyHome}\n`, "utf8"))
          .then(() => {
            child.stdout.emit("data", new TextEncoder().encode("creating venv noise that must never reach stdout\n"));
            child.emit("close", 0, null);
          });
        return child;
      }
      if (args.includes("pip")) {
        assert.equal(opts.cwd, runtimeRoot, "pip install must run in confined runtimeRoot");
        assert.equal(args[0], "-P", "pip install must run with -P");
        assert.deepEqual(opts.stdio, ["ignore", "pipe", "pipe"]);
        assert.equal(opts.env.PIP_DISABLE_PIP_VERSION_CHECK, "1");
        assert.equal(opts.env.PIP_NO_INPUT, "1");
        assert.equal(opts.env.PYTHONSAFEPATH, "1");
        assert.equal(opts.env.PYTHONNOUSERSITE, "1");
        assert.equal(opts.env.PYTHONPATH, undefined);
        assert.equal(opts.env.OPENALEX_API_KEY, undefined, "API keys must be stripped during bootstrap");
        assert.equal(opts.env.ELECTRON_RUN_AS_NODE, undefined);
        assert.equal(opts.env.SSL_CERT_FILE, "/etc/ssl/cert.pem");
        if (args.includes("--no-deps")) {
          const consoleScript = path.join(path.dirname(cmd), "essay-writer");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() => {
            child.stdout.emit("data", new TextEncoder().encode("pip output captured to pipe\n"));
            child.emit("close", 0, null);
          });
          return child;
        }
        return makeFakeChild({ code: 0, stdout: "pip output captured to pipe\n" });
      }
      if (args.includes("-c") && args[args.length - 1].includes("cryptography.hazmat.bindings._rust")) {
        assert.equal(opts.cwd, runtimeRoot, "import check must run in confined runtimeRoot");
        assert.deepEqual(opts.stdio, ["ignore", "pipe", "pipe"]);
        assert.match(args[args.length - 1], /lxml\.etree/);
        assert.match(args[args.length - 1], /pydantic_core/);
        assert.match(args[args.length - 1], /pypdfium2/);
        assert.match(args[args.length - 1], /rpds/);
        assert.match(args[args.length - 1], /essay_writer\.mcp\.server_vnext/);
        return makeFakeChild({ code: 0 });
      }
      if (args.includes("essay_writer")) {
        assert.equal(opts.stdio, "inherit");
        assert.equal(opts.env.PYTHONUTF8, "1");
        assert.equal(opts.env.PYTHONSAFEPATH, "1");
        assert.equal(opts.env.ELECTRON_RUN_AS_NODE, undefined);
        assert.equal(opts.env.OPENALEX_API_KEY, "oa-example-value");
        return makeFakeChild({ code: 0 });
      }
      return makeFakeChild({ code: 1, stderr: `unexpected spawn: ${cmd} ${args.join(" ")}` });
    };

    const exitCode = await launcher.bootstrapAndLaunch({
      argv: ["--reviewer"],
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      execPath: path.join(dir, "app", "Electron"),
      env: {
        DSH_PRIMARY_RUNTIME: path.join(dir, "dsh-python-unused"),
        PYTHONPATH: "/poison/path",
        ELECTRON_RUN_AS_NODE: "1",
        PYTHONINSPECT: "1",
        SSL_CERT_FILE: "/etc/ssl/cert.pem",
        OPENALEX_API_KEY: "oa-example-value",
      },
      fetchImpl: /** @type {any} */ (fakeFetch),
      spawnImpl: /** @type {any} */ (fakeSpawn),
      stderrWrite: (s) => {
        stderrOutput += s;
      },
    });

    assert.equal(exitCode, 0);
    assert.equal(fetchCount, 1);
    assert.match(stderrOutput, /Bootstrapping Essay Writer runtime v1\.2\.3/);
    assert.match(stderrOutput, /v1\.2\.3 is ready/);

    const pipCalls = spawnCalls.filter((c) => c.args.includes("pip"));
    assert.equal(pipCalls.length, 2);
    assert.deepEqual(pipCalls[0].args.slice(0, 7), [
      "-P",
      "-m",
      "pip",
      "install",
      "--require-hashes",
      "--only-binary=:all:",
      "-r",
    ]);
    assert.deepEqual(pipCalls[1].args.slice(0, 7), [
      "-P",
      "-m",
      "pip",
      "install",
      "--no-deps",
      "--no-build-isolation",
      "--only-binary=:all:",
    ]);

    const mcpCall = spawnCalls[spawnCalls.length - 1];
    assert.equal(mcpCall.cmd, path.join(runtimeRoot, `v${SYNTHETIC_VERSION}`, "bin", "python"));
    assert.deepEqual(mcpCall.args, ["-P", "-m", "essay_writer", "--reviewer"]);

    const readyJson = JSON.parse(
      await readFile(path.join(runtimeRoot, `v${SYNTHETIC_VERSION}`, ".ready"), "utf8"),
    );
    assert.equal(readyJson.version, SYNTHETIC_VERSION);
    assert.equal(readyJson.wheel_sha256, SYNTHETIC_WHEEL_SHA256);
    assert.equal(readyJson.python_version, "3.12.14");

    if (process.platform !== "win32") {
      const venvSt = await lstat(path.join(runtimeRoot, `v${SYNTHETIC_VERSION}`));
      assert.equal(venvSt.mode & 0o777, 0o700, "venvDir must be hardened to 0o700 after creation");
      const logSt = await lstat(path.join(runtimeRoot, "bootstrap.log"));
      assert.equal(logSt.mode & 0o777, 0o600);
    }

    await assert.rejects(() => lstat(vOld0), { code: "ENOENT" });
    assert.equal((await stat(vOld1)).isDirectory(), true);
    assert.equal((await stat(vOld2)).isDirectory(), true);
    assert.equal(await readFile(path.join(outsideTarget, "keep.txt"), "utf8"), "safe");

    // Fast path: second invocation skips fetch/venv/pip and directly spawns MCP server!
    spawnCalls.length = 0;
    const fastCode = await launcher.bootstrapAndLaunch({
      argv: [],
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      env: { OPENALEX_API_KEY: "oa-example-value" },
      fetchImpl: /** @type {any} */ (() => {
        throw new Error("fast path must not fetch");
      }),
      spawnImpl: /** @type {any} */ (fakeSpawn),
    });
    assert.equal(fastCode, 0);
    assert.equal(spawnCalls.length, 1);
    assert.deepEqual(spawnCalls[0].args, ["-P", "-m", "essay_writer"]);

    // Self-healing fast path: if base Python vanishes (dangling symlink), launcher re-bootstraps cleanly!
    await rm(basePy);
    // Restore basePy at a new private managed path for the re-bootstrap probe.
    const basePy2Dir = path.join(pyRoot, "cpython-3.12.15-macos-aarch64-none");
    const basePy2Home = path.join(basePy2Dir, "bin");
    const basePy2 = path.join(basePy2Home, "python3");
    await mkdir(basePy2Dir, { mode: 0o700 });
    await mkdir(basePy2Home, { mode: 0o700 });
    await writeFile(basePy2, "#!/bin/sh\n", { mode: 0o755 });

    spawnCalls.length = 0;
    let healedFetchCount = 0;
    const healedCode = await launcher.bootstrapAndLaunch({
      argv: [],
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      env: { OPENALEX_API_KEY: "oa-example-value" },
      fetchImpl: /** @type {any} */ (async () => {
        healedFetchCount += 1;
        return new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 });
      }),
      spawnImpl: /** @type {any} */ ((cmd, args, opts) => {
        spawnCalls.push({ cmd, args: [...args], opts });
        if (args.includes("-c") && args[args.length - 1].includes("ensurepip")) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 15], executable: basePy2 }) + "\n",
          });
        }
        if (args.includes("venv")) {
          const venvDir = args[args.length - 1];
          const venvBin = path.join(venvDir, "bin");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(venvBin, { recursive: true })
            .then(() => symlink(basePy2, path.join(venvBin, "python")))
            .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${basePy2Home}\n`, "utf8"))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (args.includes("pip") && args.includes("--no-deps")) {
          const consoleScript = path.join(path.dirname(cmd), "essay-writer");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() =>
            child.emit("close", 0, null),
          );
          return child;
        }
        return makeFakeChild({ code: 0 });
      }),
      stderrWrite: () => {},
    });
    assert.equal(healedCode, 0);
    assert.equal(healedFetchCount, 1, "vanished base Python must trigger self-healing re-bootstrap");
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("bootstrapAndLaunch propagates lock-holder failure via .install-error.json to sibling waiter without redundant retries, and upward Python walk stops at world-writable roots", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-sibling-"));
  try {
    const home = path.join(dir, "home");
    const pkgRoot = await createFakePkgRoot(dir);
    await mkdir(home, { mode: 0o700 });

    let now = 5_000_000;
    let fetchAttempts = 0;
    /** @type {(() => void) | null} */
    let releaseFirstFetch = null;

    const slowFailingFetch = () => {
      fetchAttempts += 1;
      return new Promise((_resolve, reject) => {
        releaseFirstFetch = () => reject(new Error("ECONNREFUSED"));
      });
    };

    const probeOnlySpawn = (_cmd, args) => {
      if (args.includes("-c") && args[args.length - 1].includes("ensurepip")) {
        return makeFakeChild({
          code: 0,
          stdout: JSON.stringify({ version: [3, 12, 14], executable: "/opt/student/python3" }) + "\n",
        });
      }
      return makeFakeChild({ code: 1 });
    };

    const writerAssertion = assert.rejects(
      launcher.bootstrapAndLaunch({
        argv: [],
        pkgRoot,
        homeDir: home,
        platform: "darwin",
        arch: "arm64",
        env: {},
        nowFn: () => now,
        fetchImpl: /** @type {any} */ (slowFailingFetch),
        spawnImpl: /** @type {any} */ (probeOnlySpawn),
        stderrWrite: () => {},
        lockPollIntervalMs: 10,
      }),
      /ECONNREFUSED/,
    );

    for (let i = 0; i < 50 && !releaseFirstFetch; i += 1) {
      await new Promise((r) => setTimeout(r, 5));
    }
    assert.ok(releaseFirstFetch, "writer must reach fetch while holding lock");

    const reviewerAssertion = assert.rejects(
      launcher.bootstrapAndLaunch({
        argv: ["--reviewer"],
        pkgRoot,
        homeDir: home,
        platform: "darwin",
        arch: "arm64",
        env: {},
        nowFn: () => now + 500,
        fetchImpl: /** @type {any} */ (slowFailingFetch),
        spawnImpl: /** @type {any} */ (probeOnlySpawn),
        stderrWrite: () => {},
        lockPollIntervalMs: 10,
      }),
      /ECONNREFUSED/,
    );

    releaseFirstFetch();

    await Promise.all([writerAssertion, reviewerAssertion]);
    assert.equal(fetchAttempts, 1, "sibling waiter must fail fast from .install-error.json without retrying fetch");

    // Upward Desktop Python discovery must stop at world-writable roots.
    if (process.platform !== "win32") {
      const wwRoot = path.join(dir, "ww-root");
      const decoyPy = path.join(wwRoot, "runtime", "primary-runtime", "dependencies", "python", "bin", "python3");
      const fakeExec = path.join(wwRoot, "app", "bin", "node");
      await mkdir(path.dirname(decoyPy), { recursive: true });
      await mkdir(path.dirname(fakeExec), { recursive: true });
      await writeFile(decoyPy, "#!/bin/sh\n", { mode: 0o755 });
      await writeFile(fakeExec, "#!/bin/sh\n", { mode: 0o755 });
      await chmod(wwRoot, 0o777);
      try {
        const cands = await launcher.discoverPythonCandidates({
          platform: "darwin",
          homeDir: home,
          execPath: fakeExec,
          env: {},
        });
        assert.equal(
          cands.some((c) => c.command === decoyPy),
          false,
          "upward walk must stop before world-writable root",
        );
      } finally {
        await chmod(wwRoot, 0o700);
      }
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("buildBootstrapEnv and buildLaunchEnv strip secrets/unsafe vars and enforce CWD/site isolation", () => {
  const dirtyEnv = {
    PATH: "/usr/bin",
    HTTPS_PROXY: "https://proxy.example.org:8080",
    SSL_CERT_FILE: "/etc/ssl/cert.pem",
    PYTHONPATH: "/evil",
    PYTHONHOME: "/evil",
    PYTHONSTARTUP: "/evil/startup.py",
    VIRTUAL_ENV: "/other/venv",
    CONDA_PREFIX: "/other/conda",
    PYTHONINSPECT: "1",
    PYTHONUSERBASE: "/evil/userbase",
    PIP_CONFIG_FILE: "/evil/pip.conf",
    UV_CONFIG_FILE: "/evil/uv.toml",
    UV_PYTHON_INSTALL_MIRROR: "https://mirror.example.invalid",
    uv_cache_dir: "/evil/uv-cache",
    ELECTRON_RUN_AS_NODE: "1",
    OPENALEX_API_KEY: "oa-test",
    CONSENSUS_API_KEY: "cs-test",
    XAI_API_KEY: "xai-test",
    ESSAY_WRITER_UNPAYWALL_EMAIL: "student@example.org",
    GEMINI_API_KEY: "gm-test",
    TYPESAFE_API_KEY: "ts-test",
    OPENROUTER_API_KEY: "or-test",
  };

  const bootPosix = launcher.buildBootstrapEnv(dirtyEnv, "darwin");
  for (const stripped of [
    "PYTHONPATH",
    "PYTHONHOME",
    "PYTHONSTARTUP",
    "VIRTUAL_ENV",
    "CONDA_PREFIX",
    "PYTHONINSPECT",
    "PYTHONUSERBASE",
    "PIP_CONFIG_FILE",
    "UV_CONFIG_FILE",
    "UV_PYTHON_INSTALL_MIRROR",
    "uv_cache_dir",
    "ELECTRON_RUN_AS_NODE",
    "OPENALEX_API_KEY",
    "CONSENSUS_API_KEY",
    "XAI_API_KEY",
    "ESSAY_WRITER_UNPAYWALL_EMAIL",
    "GEMINI_API_KEY",
    "TYPESAFE_API_KEY",
    "OPENROUTER_API_KEY",
  ]) {
    assert.equal(bootPosix[stripped], undefined, `${stripped} must be stripped from bootstrap env`);
  }
  assert.equal(bootPosix.PYTHONSAFEPATH, "1");
  assert.equal(bootPosix.PYTHONNOUSERSITE, "1");
  assert.equal(bootPosix.PIP_DISABLE_PIP_VERSION_CHECK, "1");
  assert.equal(bootPosix.PIP_NO_INPUT, "1");
  assert.equal(bootPosix.HTTPS_PROXY, "https://proxy.example.org:8080");
  assert.equal(bootPosix.SSL_CERT_FILE, "/etc/ssl/cert.pem");
  assert.equal(bootPosix.NoDefaultCurrentDirectoryInExePath, undefined);

  const bootWin = launcher.buildBootstrapEnv(dirtyEnv, "win32");
  assert.equal(bootWin.NoDefaultCurrentDirectoryInExePath, "1");

  const launchEnv = launcher.buildLaunchEnv(dirtyEnv);
  assert.equal(launchEnv.PYTHONSAFEPATH, "1");
  assert.equal(launchEnv.PYTHONUTF8, "1");
  assert.equal(launchEnv.ELECTRON_RUN_AS_NODE, undefined);
  assert.equal(launchEnv.PYTHONINSPECT, undefined);
  assert.equal(launchEnv.OPENALEX_API_KEY, "oa-test");
});

test("writeAll loops on partial writes and fails closed on zero-byte write", async () => {
  const written = [];
  const partialHandle = {
    async write(buf, offset, length) {
      const sliceLen = Math.min(3, length);
      written.push(...buf.subarray(offset, offset + sliceLen));
      return { bytesWritten: sliceLen, buffer: buf };
    },
  };
  const payload = new Uint8Array([1, 2, 3, 4, 5, 6, 7, 8]);
  await launcher.writeAll(/** @type {any} */ (partialHandle), payload);
  assert.deepEqual(new Uint8Array(written), payload);

  const zeroHandle = {
    async write(buf) {
      return { bytesWritten: 0, buffer: buf };
    },
  };
  await assert.rejects(
    () => launcher.writeAll(/** @type {any} */ (zeroHandle), payload),
    /Short write failure/,
  );
});

test("isStopWalkRoot normalizes trailing slashes on macOS/Windows temp dirs and stops at Windows C:\\Users", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-stop-walk-"));
  try {
    const fakeTmp = path.join(dir, "T");
    await mkdir(fakeTmp, { mode: 0o700 });
    assert.equal(
      await launcher.isStopWalkRoot(fakeTmp, {
        platform: "darwin",
        tempDir: `${fakeTmp}/`,
      }),
      true,
    );

    assert.equal(
      await launcher.isStopWalkRoot("C:\\Users\\student\\Temp", {
        platform: "win32",
        tempDir: "C:\\Users\\student\\Temp\\",
        env: { USERPROFILE: "C:\\Users\\student" },
      }),
      true,
    );
    assert.equal(
      await launcher.isStopWalkRoot("C:\\Users", {
        platform: "win32",
        tempDir: "C:\\Temp\\",
        env: { USERPROFILE: "C:\\Users\\student" },
      }),
      true,
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("checkDarwinLibraryValidation detects Hardened Runtime library validation and respects entitlements/ad-hoc/non-darwin", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-codesign-"));
  try {
    const realPy = path.join(dir, "python3.12");
    const linkPy = path.join(dir, "python3");
    await writeFile(realPy, "#!/bin/sh\n", { mode: 0o755 });
    await symlink(realPy, linkPy);

    // Non-darwin returns unblocked without calling codesign.
    let spawnCount = 0;
    const nonDarwin = await launcher.checkDarwinLibraryValidation(linkPy, {
      platform: "linux",
      spawnImpl: /** @type {any} */ (() => {
        spawnCount += 1;
        return makeFakeChild({ code: 0 });
      }),
    });
    assert.deepEqual(nonDarwin, { blocked: false, reason: "" });
    assert.equal(spawnCount, 0);

    // Hardened Runtime + real TeamIdentifier + missing disable-library-validation -> blocked.
    /** @type {Array<{ cmd: string, args: string[], opts: any }>} */
    const calls = [];
    const blocked = await launcher.checkDarwinLibraryValidation(linkPy, {
      platform: "darwin",
      cwd: dir,
      spawnImpl: /** @type {any} */ ((cmd, args, opts) => {
        calls.push({ cmd, args: [...args], opts });
        return makeFakeChild({
          code: 0,
          stderr:
            "Executable=" + realPy + "\n" +
            "CodeDirectory v=20500 size=100 flags=0x10000(runtime) hashes=1+7\n" +
            "TeamIdentifier=ABCD1234EF\n",
          stdout: '<?xml version="1.0"?><plist><dict><key>com.apple.security.cs.allow-jit</key><true/></dict></plist>\n',
        });
      }),
    });
    assert.deepEqual(blocked, { blocked: true, reason: "hardened-runtime-library-validation" });
    assert.equal(calls[0].cmd, "/usr/bin/codesign");
    assert.deepEqual(calls[0].args, ["-dv", "--entitlements", ":-", await launcher.realpathOrSelf(linkPy)]);
    assert.equal(calls[0].opts.shell, false);

    // XML <false/> for disable-library-validation -> still blocked.
    const xmlFalse = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stderr: "flags=0x10000(runtime)\nTeamIdentifier=ABCD1234EF\n",
          stdout:
            "<plist><dict><key>com.apple.security.cs.disable-library-validation</key><false/></dict></plist>\n",
        })),
    });
    assert.deepEqual(xmlFalse, { blocked: true, reason: "hardened-runtime-library-validation" });

    // Text format [Bool] false -> still blocked.
    const textFalse = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stderr: "flags=0x10000(runtime)\nTeamIdentifier=ABCD1234EF\n",
          stdout:
            "[Key] com.apple.security.cs.disable-library-validation\n[Value]\n\t[Bool] false\n",
        })),
    });
    assert.deepEqual(textFalse, { blocked: true, reason: "hardened-runtime-library-validation" });

    // XML <true/> for disable-library-validation -> allowed.
    const xmlTrue = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stderr: "flags=0x10000(runtime)\nTeamIdentifier=ABCD1234EF\n",
          stdout:
            "<plist><dict><key>com.apple.security.cs.disable-library-validation</key><true/></dict></plist>\n",
        })),
    });
    assert.deepEqual(xmlTrue, { blocked: false, reason: "" });

    // Text format [Bool] true -> allowed.
    const textTrue = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stderr: "flags=0x10000(runtime)\nTeamIdentifier=ABCD1234EF\n",
          stdout:
            "[Key] com.apple.security.cs.disable-library-validation\n[Value]\n\t[Bool] true\n",
        })),
    });
    assert.deepEqual(textTrue, { blocked: false, reason: "" });

    // Ad-hoc signed (TeamIdentifier=not set) -> allowed.
    const adHoc = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stderr: "flags=0x10000(runtime)\nTeamIdentifier=not set\n",
          stdout: "",
        })),
    });
    assert.deepEqual(adHoc, { blocked: false, reason: "" });

    // No runtime flag -> allowed.
    const noRuntime = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stderr: "flags=0x0(none)\nTeamIdentifier=ABCD1234EF\n",
          stdout: "",
        })),
    });
    assert.deepEqual(noRuntime, { blocked: false, reason: "" });

    // codesign unavailable / fails -> allowed.
    const failed = await launcher.checkDarwinLibraryValidation(realPy, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ (() => makeFakeChild({ code: 1, stderr: "not signed" })),
    });
    assert.deepEqual(failed, { blocked: false, reason: "" });
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("findSuitablePython skips Hardened-Runtime-blocked candidates and discovers private/standard macOS Python paths safely", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-macos-py-"));
  try {
    const home = path.join(dir, "home");
    const privPy = path.join(
      home,
      ".essay-writer",
      "dsh-runtime",
      "python",
      "cpython-3.12.9-macos-aarch64-none",
      "bin",
      "python3",
    );
    const uvPy = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.13.1-macos-aarch64-none",
      "bin",
      "python3",
    );
    const outsidePyDir = path.join(dir, "outside-py");
    const symUvEntry = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.14.0-macos-aarch64-none",
    );
    const groupWritableEntry = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.15.0-macos-aarch64-none",
    );
    const escapeLinkEntry = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.12.1-macos-aarch64-none",
    );
    const intraBundleEntry = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.12.2-macos-aarch64-none",
    );
    const siblingEscapeEntry = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.12.3-macos-aarch64-none",
    );
    const groupWritableBinEntry = path.join(
      home,
      ".local",
      "share",
      "uv",
      "python",
      "cpython-3.12.4-macos-aarch64-none",
    );
    await mkdir(path.dirname(privPy), { recursive: true, mode: 0o700 });
    await mkdir(path.dirname(uvPy), { recursive: true, mode: 0o700 });
    await mkdir(path.join(outsidePyDir, "bin"), { recursive: true, mode: 0o700 });
    await mkdir(path.join(groupWritableEntry, "bin"), { recursive: true, mode: 0o700 });
    await mkdir(path.join(escapeLinkEntry, "bin"), { recursive: true, mode: 0o700 });
    await mkdir(path.join(intraBundleEntry, "bin"), { recursive: true, mode: 0o700 });
    await mkdir(path.join(siblingEscapeEntry, "bin"), { recursive: true, mode: 0o700 });
    await mkdir(path.join(groupWritableBinEntry, "bin"), { recursive: true, mode: 0o700 });
    await writeFile(privPy, "#!/bin/sh\n", { mode: 0o755 });
    await writeFile(uvPy, "#!/bin/sh\n", { mode: 0o755 });
    await writeFile(path.join(outsidePyDir, "bin", "python3"), "#!/bin/sh\n", { mode: 0o755 });
    await writeFile(path.join(groupWritableEntry, "bin", "python3"), "#!/bin/sh\n", { mode: 0o755 });
    await symlink(path.join(outsidePyDir, "bin", "python3"), path.join(escapeLinkEntry, "bin", "python3"));
    await writeFile(path.join(intraBundleEntry, "bin", "python3.12"), "#!/bin/sh\n", { mode: 0o755 });
    await symlink("python3.12", path.join(intraBundleEntry, "bin", "python3"));
    await symlink(
      path.join(groupWritableEntry, "bin", "python3"),
      path.join(siblingEscapeEntry, "bin", "python3"),
    );
    await writeFile(path.join(groupWritableBinEntry, "bin", "python3"), "#!/bin/sh\n", { mode: 0o755 });
    await symlink(outsidePyDir, symUvEntry);
    if (process.platform !== "win32") {
      await chmod(groupWritableEntry, 0o775);
      await chmod(path.join(groupWritableBinEntry, "bin"), 0o775);
    }

    const primaryRt = path.join(dir, "primary-rt");
    const dshPy = path.join(primaryRt, "dependencies", "python", "bin", "python3");
    await mkdir(path.dirname(dshPy), { recursive: true });
    await writeFile(dshPy, "#!/bin/sh\n", { mode: 0o755 });

    const cands = await launcher.discoverPythonCandidates({
      platform: "darwin",
      homeDir: home,
      execPath: path.join(dir, "app", "Electron"),
      env: { DSH_PRIMARY_RUNTIME: primaryRt },
    });
    const cmds = cands.map((c) => c.command);
    // Private managed Python comes first, then DSH bundled Python.
    assert.equal(cmds[0], privPy);
    assert.equal(cmds[1], dshPy);
    // Standard trusted macOS paths included (including intra-bundle symlink).
    for (const expected of [
      "/opt/homebrew/bin/python3.15",
      "/opt/homebrew/bin/python3.12",
      "/opt/homebrew/bin/python3",
      "/usr/local/bin/python3.12",
      "/usr/local/bin/python3",
      "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3",
      path.join(home, ".local", "bin", "python3.12"),
      uvPy,
      path.join(intraBundleEntry, "bin", "python3"),
    ]) {
      assert.equal(cmds.includes(expected), true, `missing expected candidate ${expected}`);
    }
    // Symlinked subdir, escaping symlinks (outside or into rejected sibling), and group-writable dirs skipped.
    assert.equal(cmds.includes(path.join(symUvEntry, "bin", "python3")), false);
    assert.equal(cmds.includes(path.join(escapeLinkEntry, "bin", "python3")), false);
    assert.equal(cmds.includes(path.join(siblingEscapeEntry, "bin", "python3")), false);
    if (process.platform !== "win32") {
      assert.equal(cmds.includes(path.join(groupWritableEntry, "bin", "python3")), false);
      assert.equal(cmds.includes(path.join(groupWritableBinEntry, "bin", "python3")), false);
      await chmod(groupWritableEntry, 0o700);
      await chmod(path.join(groupWritableBinEntry, "bin"), 0o700);
    }

    // Symlinked root `~/.essay-writer/dsh-runtime/python` skipped.
    const symHome = path.join(dir, "sym-home");
    await mkdir(path.join(symHome, ".essay-writer", "dsh-runtime"), { recursive: true, mode: 0o700 });
    await symlink(
      path.join(home, ".essay-writer", "dsh-runtime", "python"),
      path.join(symHome, ".essay-writer", "dsh-runtime", "python"),
    );
    const symCands = await launcher.discoverPythonCandidates({
      platform: "darwin",
      homeDir: symHome,
      execPath: path.join(dir, "app", "Electron"),
      env: {},
    });
    assert.equal(
      symCands.some((c) => c.command.includes(".essay-writer/dsh-runtime/python")),
      false,
    );

    // findSuitablePython skips Hardened-Runtime-blocked DSH Python and picks Homebrew Python.
    const checked = [];
    const found = await launcher.findSuitablePython({
      platform: "darwin",
      homeDir: path.join(dir, "empty-home"),
      execPath: path.join(dir, "app", "Electron"),
      env: { DSH_PRIMARY_RUNTIME: primaryRt },
      codesignCheck: async (exe) => {
        checked.push(exe);
        if (exe === dshPy) {
          return { blocked: true, reason: "hardened-runtime-library-validation" };
        }
        return { blocked: false, reason: "" };
      },
      spawnImpl: /** @type {any} */ ((cmd) => {
        if (cmd === dshPy) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 8], executable: dshPy }) + "\n",
          });
        }
        if (cmd === "/opt/homebrew/bin/python3.12") {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 9], executable: cmd }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });
    assert.equal(found.executable, "/opt/homebrew/bin/python3.12");
    assert.equal(checked.includes(dshPy), true);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("uv 0.13.7 manifest digests and URL allowlists remain strictly pinned and isolated from wheel URL validation", () => {
  assert.equal(launcher.UV_VERSION, "0.13.7");
  assert.equal(launcher.UV_RELEASES["darwin/arm64"].filename, "uv-aarch64-apple-darwin.tar.gz");
  assert.equal(
    launcher.UV_RELEASES["darwin/arm64"].sha256,
    "81b811b57e4624df7ed3aac148e0359100d9962f3d9dce00aec533dc2e086731",
  );
  assert.equal(
    launcher.UV_RELEASES["linux/x64"].sha256,
    "c5221ff41b7892bfc223543883600125f6a47fe845093e0f5bdff4f359196d83",
  );
  assert.equal(
    launcher.UV_RELEASES["linux/arm64"].sha256,
    "71279f8d3c67241e807b9d8db872d1bf541579fb9f08b7d1eb1682196d1e57dc",
  );
  assert.equal(
    launcher.UV_RELEASES["win32/x64"].sha256,
    "0cdc5b38fe5a8168ed6a25814f5ba43c21d313dd3187314fccb37b7cec46e021",
  );
  assert.equal(
    launcher.UV_RELEASES["win32/arm64"].sha256,
    "505d9e65e7692bac3ddf98c66754aa26c5050c409c184af30a881a0a72cc85e3",
  );

  const uvUrl =
    "https://github.com/astral-sh/uv/releases/download/0.13.7/uv-aarch64-apple-darwin.tar.gz";
  // Wheel URL validator must still reject uv URLs.
  assert.throws(() => launcher.validateWheelAssetUrl(uvUrl), /not allowed/);
  // uv URL validator accepts exact pinned uv release URL and redirect asset hosts.
  assert.equal(launcher.validateUvAssetUrl(uvUrl), uvUrl);
  assert.equal(
    launcher.validateUvAssetUrl("https://objects.githubusercontent.com/uv-release?sig=ok"),
    "https://objects.githubusercontent.com/uv-release?sig=ok",
  );
  for (const bad of [
    SYNTHETIC_WHEEL_URL,
    "http://github.com/astral-sh/uv/releases/download/0.13.7/uv-aarch64-apple-darwin.tar.gz",
    "https://github.com:8443/astral-sh/uv/releases/download/0.13.7/uv-aarch64-apple-darwin.tar.gz",
    ["https://user:pass", "github.com/astral-sh/uv/releases/download/0.13.7/uv.tar.gz"].join("@"),
    "https://github.com/astral-sh/uv/releases/download/0.13.6/uv-aarch64-apple-darwin.tar.gz",
    "https://github.com/astral-sh/uv/releases/download/0.13.7/../0.13.6/uv.tar.gz",
    "https://github.com/astral-sh/uv/releases/download/0.13.7/%2e%2e/0.13.6/uv.tar.gz",
    "https://github.com/astral-sh/uv/releases/download/0.13.7/uv%5Cbad.tar.gz",
    "https://evil.example.com/astral-sh/uv/releases/download/0.13.7/uv.tar.gz",
  ]) {
    assert.throws(() => launcher.validateUvAssetUrl(bad), `expected uv URL rejection for ${bad}`);
  }
});

test("provisionPrivatePythonWithUv enforces opt-out, musl refusal, SHA-256 check, symlink refusal, UV_NO_CONFIG, and uv reuse", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-uv-provision-"));
  try {
    const home = path.join(dir, "home");
    await mkdir(home, { mode: 0o700 });
    const runtimeRoot = await launcher.ensureConfinedDir(home, [".essay-writer", "dsh-runtime"]);
    const fakeArchiveBytes = new TextEncoder().encode("fake-uv-tar-gz-bytes");
    const fakeArchiveSha = launcher.sha256Hex(fakeArchiveBytes);
    const releaseOverride = {
      filename: "uv-aarch64-apple-darwin.tar.gz",
      sha256: fakeArchiveSha,
    };

    // 1. Opt-out via ESSAY_WRITER_DSH_NO_UV_DOWNLOAD.
    for (const optOut of ["1", "true", "YES"]) {
      let fetched = false;
      await assert.rejects(
        () =>
          launcher.provisionPrivatePythonWithUv({
            platform: "darwin",
            arch: "arm64",
            homeDir: home,
            runtimeRoot,
            env: { ESSAY_WRITER_DSH_NO_UV_DOWNLOAD: optOut },
            fetchImpl: /** @type {any} */ (async () => {
              fetched = true;
              return new Response(fakeArchiveBytes, { status: 200 });
            }),
          }),
        /ESSAY_WRITER_DSH_NO_UV_DOWNLOAD/,
      );
      assert.equal(fetched, false);
    }

    // 2. Linux musl refusal (via /lib scan).
    const muslLib = path.join(dir, "musl-lib");
    await mkdir(muslLib, { recursive: true });
    await writeFile(path.join(muslLib, "ld-musl-x86_64.so.1"), "", "utf8");
    let muslFetched = false;
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "linux",
          arch: "x64",
          homeDir: home,
          runtimeRoot,
          env: {},
          linuxLibDir: muslLib,
          fetchImpl: /** @type {any} */ (async () => {
            muslFetched = true;
            return new Response(fakeArchiveBytes, { status: 200 });
          }),
        }),
      /musl/i,
    );
    assert.equal(muslFetched, false);

    // 3. SHA-256 mismatch leaves no uv binary installed.
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "darwin",
          arch: "arm64",
          homeDir: home,
          runtimeRoot,
          env: {},
          fetchImpl: /** @type {any} */ (async () =>
            new Response(new TextEncoder().encode("tampered-uv-bytes"), { status: 200 })),
          uvReleaseOverride: releaseOverride,
          stderrWrite: () => {},
        }),
      /SHA-256 verification failed/,
    );
    await assert.rejects(() => lstat(path.join(runtimeRoot, "uv-bin", "uv")), { code: "ENOENT" });

    // 4. Symlink extracted inside archive is refused.
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "darwin",
          arch: "arm64",
          homeDir: home,
          runtimeRoot,
          env: {},
          fetchImpl: /** @type {any} */ (async () => new Response(fakeArchiveBytes, { status: 200 })),
          uvReleaseOverride: releaseOverride,
          stderrWrite: () => {},
          spawnImpl: /** @type {any} */ ((cmd, args) => {
            if (cmd === "/usr/bin/tar") {
              const extractDir = args[3];
              const stemDir = path.join(extractDir, "uv-aarch64-apple-darwin");
              const child = new EventEmitter();
              child.stdout = new EventEmitter();
              child.stderr = new EventEmitter();
              child.kill = () => true;
              mkdir(stemDir, { recursive: true })
                .then(() => symlink("/bin/sh", path.join(stemDir, "uv")))
                .then(() => child.emit("close", 0, null));
              return child;
            }
            return makeFakeChild({ code: 1 });
          }),
        }),
      /symbolic link/i,
    );
    await assert.rejects(() => lstat(path.join(runtimeRoot, "uv-bin", "uv")), { code: "ENOENT" });

    // 4b. Hard-linked extracted uv binary is refused on POSIX.
    if (process.platform !== "win32") {
      await assert.rejects(
        () =>
          launcher.provisionPrivatePythonWithUv({
            platform: "darwin",
            arch: "arm64",
            homeDir: home,
            runtimeRoot,
            env: {},
            fetchImpl: /** @type {any} */ (async () => new Response(fakeArchiveBytes, { status: 200 })),
            uvReleaseOverride: releaseOverride,
            stderrWrite: () => {},
            spawnImpl: /** @type {any} */ ((cmd, args) => {
              if (cmd === "/usr/bin/tar") {
                const extractDir = args[3];
                const stemDir = path.join(extractDir, "uv-aarch64-apple-darwin");
                const child = new EventEmitter();
                child.stdout = new EventEmitter();
                child.stderr = new EventEmitter();
                child.kill = () => true;
                mkdir(stemDir, { recursive: true })
                  .then(() => writeFile(path.join(stemDir, "uv"), "#!/bin/sh\n", { mode: 0o755 }))
                  .then(() => link(path.join(stemDir, "uv"), path.join(stemDir, "uv-hardlink")))
                  .then(() => child.emit("close", 0, null));
                return child;
              }
              return makeFakeChild({ code: 1 });
            }),
          }),
        /hard-linked/i,
      );
      await assert.rejects(() => lstat(path.join(runtimeRoot, "uv-bin", "uv")), { code: "ENOENT" });
    }

    // 5. Full happy path: download -> hash verify -> /usr/bin/tar -> install 0o700 uv -> python install -> find -> probe.
    const installedUvPath = path.join(runtimeRoot, "uv-bin", "uv");
    const pythonDir = path.join(runtimeRoot, "python");
    const foundPyPath = path.join(pythonDir, "cpython-3.12.9-macos-aarch64-none", "bin", "python3");
    await mkdir(path.dirname(foundPyPath), { recursive: true, mode: 0o700 });
    await writeFile(foundPyPath, "#!/bin/sh\n", { mode: 0o755 });
    const realFoundPyPath = await launcher.realpathOrSelf(foundPyPath);
    /** @type {Array<{ cmd: string, args: string[], opts: any }>} */
    const uvCalls = [];
    let fetchCalls = 0;

    const provisioned = await launcher.provisionPrivatePythonWithUv({
      platform: "darwin",
      arch: "arm64",
      homeDir: home,
      runtimeRoot,
      env: {
        OPENALEX_API_KEY: "oa-must-strip",
        XAI_API_KEY: "xai-must-strip",
        ESSAY_WRITER_UNPAYWALL_EMAIL: "student@example.org",
        UV_CONFIG_FILE: "/evil/uv.toml",
        UV_PYTHON_INSTALL_MIRROR: "https://mirror.example.invalid",
      },
      fetchImpl: /** @type {any} */ (async (url) => {
        fetchCalls += 1;
        assert.equal(
          String(url),
          "https://github.com/astral-sh/uv/releases/download/0.13.7/uv-aarch64-apple-darwin.tar.gz",
        );
        return new Response(fakeArchiveBytes, { status: 200 });
      }),
      uvReleaseOverride: releaseOverride,
      codesignCheck: async () => ({ blocked: false, reason: "" }),
      spawnImpl: /** @type {any} */ ((cmd, args, opts) => {
        uvCalls.push({ cmd, args: [...args], opts });
        assert.equal(opts.shell, false);
        assert.equal(opts.windowsHide, true);
        assert.deepEqual(opts.stdio, ["ignore", "pipe", "pipe"]);
        if (cmd === "/usr/bin/tar") {
          assert.equal(args[0], "-xzf");
          assert.equal(args[2], "-C");
          const extractDir = args[3];
          assert.equal(opts.cwd, extractDir);
          const stemDir = path.join(extractDir, "uv-aarch64-apple-darwin");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(stemDir, { recursive: true })
            .then(() => writeFile(path.join(stemDir, "uv"), "#!/bin/sh\n", { mode: 0o755 }))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (cmd === installedUvPath && args[0] === "--version") {
          return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
        }
        if (cmd === installedUvPath && args[0] === "python" && args[1] === "install") {
          assert.deepEqual(args, ["python", "install", "3.12", "--install-dir", pythonDir]);
          assert.equal(opts.cwd, runtimeRoot);
          assert.equal(opts.env.UV_PYTHON_INSTALL_DIR, pythonDir);
          assert.equal(opts.env.UV_PYTHON_PREFERENCE, "only-managed");
          assert.equal(opts.env.UV_NO_CONFIG, "1");
          assert.equal(opts.env.UV_PYTHON_INSTALL_MIRROR, undefined);
          assert.equal(opts.env.UV_CONFIG_FILE, undefined);
          assert.equal(opts.env.OPENALEX_API_KEY, undefined);
          assert.equal(opts.env.XAI_API_KEY, undefined);
          assert.equal(opts.env.ESSAY_WRITER_UNPAYWALL_EMAIL, undefined);
          return makeFakeChild({ code: 0 });
        }
        if (cmd === installedUvPath && args[0] === "python" && args[1] === "find") {
          assert.deepEqual(args, ["python", "find", "3.12"]);
          assert.equal(opts.env.UV_PYTHON_INSTALL_DIR, pythonDir);
          assert.equal(opts.env.UV_PYTHON_PREFERENCE, "only-managed");
          assert.equal(opts.env.UV_NO_CONFIG, "1");
          assert.equal(args.includes("--managed-python"), false);
          return makeFakeChild({ code: 0, stdout: `${foundPyPath}\n` });
        }
        if (cmd === realFoundPyPath) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 9], executable: foundPyPath }) + "\n",
          });
        }
        return makeFakeChild({ code: 1, stderr: `unexpected ${cmd} ${args.join(" ")}` });
      }),
      stderrWrite: () => {},
    });
    assert.equal(fetchCalls, 1);
    assert.equal(provisioned.executable, foundPyPath);
    assert.deepEqual(provisioned.version, [3, 12, 9]);
    if (process.platform !== "win32") {
      const uvSt = await lstat(installedUvPath);
      assert.equal(uvSt.mode & 0o777, 0o700);
    }

    // 5b. uv python find returning a sibling prefix-collision path (`python-evil/...`) is refused.
    const evilSiblingPy = path.join(runtimeRoot, "python-evil", "bin", "python3");
    await mkdir(path.dirname(evilSiblingPy), { recursive: true, mode: 0o700 });
    await writeFile(evilSiblingPy, "#!/bin/sh\n", { mode: 0o755 });
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "darwin",
          arch: "arm64",
          homeDir: home,
          runtimeRoot,
          env: {},
          codesignCheck: async () => ({ blocked: false, reason: "" }),
          spawnImpl: /** @type {any} */ ((cmd, args) => {
            if (cmd === installedUvPath && args[0] === "--version") {
              return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
            }
            if (cmd === installedUvPath && args[0] === "python" && args[1] === "install") {
              return makeFakeChild({ code: 0 });
            }
            if (cmd === installedUvPath && args[0] === "python" && args[1] === "find") {
              return makeFakeChild({ code: 0, stdout: `${evilSiblingPy}\n` });
            }
            return makeFakeChild({ code: 1 });
          }),
          stderrWrite: () => {},
        }),
      /outside the confined runtime python directory/i,
    );

    // 5c. External symlink outside pythonDir pointing INTO realPythonDir is rejected.
    const externalSymPy = path.join(dir, "external-symlink-to-managed-py");
    await symlink(foundPyPath, externalSymPy);
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "darwin",
          arch: "arm64",
          homeDir: home,
          runtimeRoot,
          env: {},
          codesignCheck: async () => ({ blocked: false, reason: "" }),
          spawnImpl: /** @type {any} */ ((cmd, args) => {
            if (cmd === installedUvPath && args[0] === "--version") {
              return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
            }
            if (cmd === installedUvPath && args[0] === "python" && args[1] === "install") {
              return makeFakeChild({ code: 0 });
            }
            if (cmd === installedUvPath && args[0] === "python" && args[1] === "find") {
              return makeFakeChild({ code: 0, stdout: `${externalSymPy}\n` });
            }
            return makeFakeChild({ code: 1 });
          }),
          stderrWrite: () => {},
        }),
      /outside the confined runtime python directory/i,
    );

    // 6. Reuse existing uv binary without re-downloading.
    let secondFetch = 0;
    const reused = await launcher.provisionPrivatePythonWithUv({
      platform: "darwin",
      arch: "arm64",
      homeDir: home,
      runtimeRoot,
      env: {},
      fetchImpl: /** @type {any} */ (async () => {
        secondFetch += 1;
        return new Response(fakeArchiveBytes, { status: 200 });
      }),
      codesignCheck: async () => ({ blocked: false, reason: "" }),
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (cmd === installedUvPath && args[0] === "--version") {
          return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
        }
        if (cmd === installedUvPath && args[0] === "python" && args[1] === "install") {
          return makeFakeChild({ code: 0 });
        }
        if (cmd === installedUvPath && args[0] === "python" && args[1] === "find") {
          return makeFakeChild({ code: 0, stdout: `${foundPyPath}\n` });
        }
        if (cmd === realFoundPyPath) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 9], executable: foundPyPath }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
      stderrWrite: () => {},
    });
    assert.equal(secondFetch, 0, "existing valid uv binary must be reused");
    assert.equal(reused.executable, foundPyPath);

    // 7. Windows win32/x64 path pins absolute System32\tar.exe (never unqualified "tar.exe") and locates root uv.exe.
    const winHome = path.join(dir, "win-home");
    const fakeSysRoot = path.join(dir, "fake-windows");
    const fakeWinTar = path.join(fakeSysRoot, "System32", "tar.exe");
    await mkdir(winHome, { mode: 0o700 });
    await mkdir(path.dirname(fakeWinTar), { recursive: true, mode: 0o700 });
    await writeFile(fakeWinTar, "MZ-fake-tar");
    const winRuntimeRoot = await launcher.ensureConfinedDir(winHome, [".essay-writer", "dsh-runtime"], {
      platform: "win32",
    });
    const winZipBytes = new TextEncoder().encode("fake-uv-win-zip-bytes");
    const winReleaseOverride = {
      filename: "uv-x86_64-pc-windows-msvc.zip",
      sha256: launcher.sha256Hex(winZipBytes),
    };
    const winUvPath = path.join(winRuntimeRoot, "uv-bin", "uv.exe");
    const winPyPath = path.join(winRuntimeRoot, "python", "cpython-3.12.9-windows-x86_64-none", "python.exe");
    await mkdir(path.dirname(winPyPath), { recursive: true, mode: 0o700 });
    await writeFile(winPyPath, "MZ-fake-python");
    const realWinPyPath = await launcher.realpathOrSelf(winPyPath);
    let sawWinTar = false;
    const winProvisioned = await launcher.provisionPrivatePythonWithUv({
      platform: "win32",
      arch: "x64",
      homeDir: winHome,
      runtimeRoot: winRuntimeRoot,
      env: { SystemRoot: fakeSysRoot },
      fetchImpl: /** @type {any} */ (async () => new Response(winZipBytes, { status: 200 })),
      uvReleaseOverride: winReleaseOverride,
      stderrWrite: () => {},
      spawnImpl: /** @type {any} */ ((cmd, args, opts) => {
        if (cmd === "tar.exe") {
          throw new Error("must never spawn unqualified tar.exe on Windows");
        }
        if (cmd === fakeWinTar) {
          sawWinTar = true;
          assert.equal(args[0], "-xf");
          assert.equal(args[2], "-C");
          assert.equal(opts.cwd, args[3]);
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(path.join(args[3], "uv.exe"), "MZ-fake-uv")
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (cmd === winUvPath && args[0] === "--version") {
          return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
        }
        if (cmd === winUvPath && args[0] === "python" && args[1] === "install") {
          return makeFakeChild({ code: 0 });
        }
        if (cmd === winUvPath && args[0] === "python" && args[1] === "find") {
          return makeFakeChild({ code: 0, stdout: `${winPyPath}\n` });
        }
        if (cmd === realWinPyPath) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 9], executable: winPyPath }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });
    assert.equal(sawWinTar, true);
    assert.equal(winProvisioned.executable, winPyPath);

    // 7b. Symlinked Windows System32\tar.exe fails closed.
    const symSysRoot = path.join(dir, "sym-windows");
    await mkdir(path.join(symSysRoot, "System32"), { recursive: true, mode: 0o700 });
    await symlink(fakeWinTar, path.join(symSysRoot, "System32", "tar.exe"));
    const winHome2 = path.join(dir, "win-home2");
    await mkdir(winHome2, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "win32",
          arch: "x64",
          homeDir: winHome2,
          env: { SystemRoot: symSysRoot },
          fetchImpl: /** @type {any} */ (async () => new Response(winZipBytes, { status: 200 })),
          uvReleaseOverride: winReleaseOverride,
          stderrWrite: () => {},
        }),
      /symbolic link.*tar\.exe/i,
    );

    // 7c. Symlinked System32 dir and UNC / relative / traversal SystemRoot fail closed (case-insensitive env lookup).
    const sym32SysRoot = path.join(dir, "sym32-windows");
    await mkdir(sym32SysRoot, { recursive: true, mode: 0o700 });
    await symlink(path.join(fakeSysRoot, "System32"), path.join(sym32SysRoot, "System32"));
    await assert.rejects(
      () =>
        launcher.provisionPrivatePythonWithUv({
          platform: "win32",
          arch: "x64",
          homeDir: winHome2,
          env: { systemroot: sym32SysRoot },
          fetchImpl: /** @type {any} */ (async () => new Response(winZipBytes, { status: 200 })),
          uvReleaseOverride: winReleaseOverride,
          stderrWrite: () => {},
        }),
      /symbolic link.*System32/i,
    );
    for (const badRoot of ["\\\\example\\share\\Windows", "//example/share/Windows", "\\/example\\share\\Windows", "/\\example/share/Windows", "relative\\Windows", `${fakeSysRoot}/../fake-windows`]) {
      await assert.rejects(
        () =>
          launcher.provisionPrivatePythonWithUv({
            platform: "win32",
            arch: "x64",
            homeDir: winHome2,
            env: { SYSTEMROOT: badRoot },
            fetchImpl: /** @type {any} */ (async () => new Response(winZipBytes, { status: 200 })),
            uvReleaseOverride: winReleaseOverride,
            stderrWrite: () => {},
          }),
        /SystemRoot is invalid/i,
      );
    }
    assert.equal(launcher.SANITY_IMPORT_TIMEOUT_MS, 30_000);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("bootstrapAndLaunch triggers provisionPythonImpl only when findPythonImpl fails, and gates .ready on native-module smoke check", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-smoke-fallback-"));
  try {
    const home = path.join(dir, "home");
    const pkgRoot = await createFakePkgRoot(dir);
    await mkdir(home, { mode: 0o700 });
    const runtimeRoot = path.join(home, ".essay-writer", "dsh-runtime");
    const basePyHome = path.join(dir, "priv-py", "bin");
    const basePy = path.join(basePyHome, "python3");
    await mkdir(basePyHome, { recursive: true });
    await writeFile(basePy, "#!/bin/sh\n", { mode: 0o755 });

    let provisionCalled = 0;
    let stderrBuf = "";
    await assert.rejects(
      () =>
        launcher.bootstrapAndLaunch({
          argv: [],
          pkgRoot,
          homeDir: home,
          platform: "darwin",
          arch: "arm64",
          env: {},
          findPythonImpl: async () => {
            throw new Error("No suitable Python 3.12+ interpreter found.");
          },
          provisionPythonImpl: async () => {
            provisionCalled += 1;
            return {
              command: basePy,
              prefixArgs: [],
              executable: basePy,
              version: [3, 12, 9],
              source: "managed",
            };
          },
          fetchImpl: /** @type {any} */ (async () => new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
          spawnImpl: /** @type {any} */ ((_cmd, args) => {
            if (args.includes("venv")) {
              const venvDir = args[args.length - 1];
              const venvBin = path.join(venvDir, "bin");
              const child = new EventEmitter();
              child.stdout = new EventEmitter();
              child.stderr = new EventEmitter();
              child.kill = () => true;
              mkdir(venvBin, { recursive: true })
                .then(() => symlink(basePy, path.join(venvBin, "python")))
                .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${basePyHome}\n`, "utf8"))
                .then(() => child.emit("close", 0, null));
              return child;
            }
            if (args.includes("pip")) {
              return makeFakeChild({ code: 0 });
            }
            if (args.includes("-c") && args[args.length - 1].includes("cryptography.hazmat.bindings._rust")) {
              return makeFakeChild({
                code: 1,
                stderr: "ImportError: dlopen(_rust.abi3.so): library validation failed",
              });
            }
            return makeFakeChild({ code: 1 });
          }),
          stderrWrite: (s) => {
            stderrBuf += s;
          },
        }),
      /library validation failed/,
    );
    assert.equal(provisionCalled, 1);
    assert.match(stderrBuf, /Provisioning private Python 3\.12/);
    // `.ready` must NOT be written when native import smoke check fails.
    await assert.rejects(
      () => lstat(path.join(runtimeRoot, `v${SYNTHETIC_VERSION}`, ".ready")),
      { code: "ENOENT" },
    );
    const errJson = JSON.parse(
      await readFile(path.join(runtimeRoot, ".install-error.json"), "utf8"),
    );
    assert.match(errJson.message, /library validation failed/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("provisionPrivatePythonWithUv handles Windows 8.3 short paths and verbatim drive prefixes while rejecting escapes and UNC paths", async () => {
  assert.equal(
    launcher.stripWin32VerbatimDrivePrefix("\\\\?\\C:\\Users\\student\\py.exe", "win32"),
    "C:\\Users\\student\\py.exe",
  );
  assert.equal(
    launcher.stripWin32VerbatimDrivePrefix("\\\\?\\UNC\\example\\share\\py.exe", "win32"),
    "\\\\?\\UNC\\example\\share\\py.exe",
  );
  assert.equal(
    launcher.stripWin32VerbatimDrivePrefix("\\\\?\\C:\\Users\\student\\py.exe", "linux"),
    "\\\\?\\C:\\Users\\student\\py.exe",
  );
  assert.equal(launcher.isAbsoluteNonUncPath("\\\\?\\C:\\Users\\student\\py.exe", "win32"), true);
  assert.equal(
    launcher.isAbsoluteNonUncPath("\\\\?\\UNC\\example\\share\\py.exe", "win32"),
    false,
  );
  assert.equal(launcher.isAbsoluteNonUncPath("\\\\example\\share\\py.exe", "win32"), false);
  assert.equal(launcher.isAbsoluteNonUncPath("//example/share/py.exe", "win32"), false);

  const dir = await mkdtemp(path.join(tmpdir(), "dsh-win-shortpath-"));
  try {
    const home = path.join(dir, "student~1");
    await mkdir(home, { mode: 0o700 });
    const runtimeRoot = await launcher.ensureConfinedDir(home, [".essay-writer", "dsh-runtime"], {
      platform: "win32",
    });
    const uvBinDir = await launcher.ensureConfinedDir(
      home,
      [".essay-writer", "dsh-runtime", "uv-bin"],
      { platform: "win32" },
    );
    const pythonDir = await launcher.ensureConfinedDir(
      home,
      [".essay-writer", "dsh-runtime", "python"],
      { platform: "win32" },
    );
    const winUvPath = path.join(uvBinDir, "uv.exe");
    await writeFile(winUvPath, "MZ-fake-uv");

    const shortWinPythonDir = "C:\\Users\\student~1\\.essay-writer\\dsh-runtime\\python";
    const longWinPythonDir = "C:\\Users\\student name\\.essay-writer\\dsh-runtime\\python";
    const verbatimFoundPy =
      "\\\\?\\C:\\Users\\student name\\.essay-writer\\dsh-runtime\\python\\cpython-3.12.9-windows-x86_64-none\\python.exe";
    const expectedNormalizedPy =
      "C:\\Users\\student name\\.essay-writer\\dsh-runtime\\python\\cpython-3.12.9-windows-x86_64-none\\python.exe";
    const shortFoundPy =
      "C:\\Users\\student~1\\.essay-writer\\dsh-runtime\\python\\cpython-3.12.9-windows-x86_64-none\\python.exe";

    const fakeRealpath = (p) => {
      if (p === pythonDir || p === shortWinPythonDir) {
        return `\\\\?\\${longWinPythonDir}`;
      }
      if (p.includes("student~1")) {
        return p.replace("student~1", "student name");
      }
      return p;
    };

    /** @type {string[]} */
    const probedCommands = [];
    const resVerbatim = await launcher.provisionPrivatePythonWithUv({
      platform: "win32",
      arch: "x64",
      homeDir: home,
      runtimeRoot,
      env: {},
      realpathImpl: fakeRealpath,
      stderrWrite: () => {},
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (cmd === winUvPath && args[0] === "--version") {
          return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
        }
        if (cmd === winUvPath && args[0] === "python" && args[1] === "install") {
          return makeFakeChild({ code: 0 });
        }
        if (cmd === winUvPath && args[0] === "python" && args[1] === "find") {
          return makeFakeChild({ code: 0, stdout: `${verbatimFoundPy}\n` });
        }
        probedCommands.push(cmd);
        if (cmd === expectedNormalizedPy) {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 12, 9],
                executable: expectedNormalizedPy,
                machine: "AMD64",
                gil_enabled: true,
              }) + "\n",
          });
        }
        return makeFakeChild({ code: 1, stderr: `unexpected ${cmd}` });
      }),
    });
    assert.equal(resVerbatim.command, expectedNormalizedPy);
    assert.equal(resVerbatim.executable, expectedNormalizedPy);
    assert.deepEqual(probedCommands, [expectedNormalizedPy]);

    probedCommands.length = 0;
    const resShort = await launcher.provisionPrivatePythonWithUv({
      platform: "win32",
      arch: "x64",
      homeDir: home,
      runtimeRoot,
      env: {},
      realpathImpl: fakeRealpath,
      stderrWrite: () => {},
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (cmd === winUvPath && args[0] === "--version") {
          return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
        }
        if (cmd === winUvPath && args[0] === "python" && args[1] === "install") {
          return makeFakeChild({ code: 0 });
        }
        if (cmd === winUvPath && args[0] === "python" && args[1] === "find") {
          return makeFakeChild({ code: 0, stdout: `${shortFoundPy}\n` });
        }
        probedCommands.push(cmd);
        if (cmd === expectedNormalizedPy) {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 12, 9],
                executable: expectedNormalizedPy,
                machine: "AMD64",
                gil_enabled: true,
              }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });
    assert.equal(resShort.command, expectedNormalizedPy);
    assert.deepEqual(probedCommands, [expectedNormalizedPy]);

    for (const preRealpathRejected of [
      "\\\\?\\UNC\\example\\share\\.essay-writer\\dsh-runtime\\python\\cpython-3.12\\python.exe",
      "\\\\example\\share\\python.exe",
      "//example/share/python.exe",
      "cpython-3.12.9-windows-x86_64-none\\python.exe",
    ]) {
      let realpathCalls = 0;
      await assert.rejects(
        () =>
          launcher.provisionPrivatePythonWithUv({
            platform: "win32",
            arch: "x64",
            homeDir: home,
            runtimeRoot,
            env: {},
            realpathImpl: (p) => {
              realpathCalls += 1;
              return fakeRealpath(p);
            },
            stderrWrite: () => {},
            spawnImpl: /** @type {any} */ ((cmd, args) => {
              if (cmd === winUvPath && args[0] === "--version") {
                return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
              }
              if (cmd === winUvPath && args[0] === "python" && args[1] === "install") {
                return makeFakeChild({ code: 0 });
              }
              if (cmd === winUvPath && args[0] === "python" && args[1] === "find") {
                return makeFakeChild({ code: 0, stdout: `${preRealpathRejected}\n` });
              }
              return makeFakeChild({ code: 1 });
            }),
          }),
        /outside the confined runtime python directory/i,
        `expected rejection for ${preRealpathRejected}`,
      );
      assert.equal(
        realpathCalls,
        0,
        `UNC/relative path ${preRealpathRejected} must be rejected before calling realpath`,
      );
    }

    for (const escapePath of [
      "\\\\?\\C:\\Users\\student name\\.essay-writer\\dsh-runtime\\python-evil\\python.exe",
      "\\\\?\\C:\\Other\\python.exe",
    ]) {
      await assert.rejects(
        () =>
          launcher.provisionPrivatePythonWithUv({
            platform: "win32",
            arch: "x64",
            homeDir: home,
            runtimeRoot,
            env: {},
            realpathImpl: fakeRealpath,
            stderrWrite: () => {},
            spawnImpl: /** @type {any} */ ((cmd, args) => {
              if (cmd === winUvPath && args[0] === "--version") {
                return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
              }
              if (cmd === winUvPath && args[0] === "python" && args[1] === "install") {
                return makeFakeChild({ code: 0 });
              }
              if (cmd === winUvPath && args[0] === "python" && args[1] === "find") {
                return makeFakeChild({ code: 0, stdout: `${escapePath}\n` });
              }
              return makeFakeChild({ code: 1 });
            }),
          }),
        /outside the confined runtime python directory/i,
        `expected rejection for ${escapePath}`,
      );
    }

    const winManagedSub = path.join(pythonDir, "cpython-3.12.9-windows-x86_64-none");
    await mkdir(winManagedSub, { recursive: true, mode: 0o700 });
    await writeFile(path.join(winManagedSub, "python.exe"), "MZ-fake-python");
    const winCands = await launcher.discoverPythonCandidates({
      platform: "win32",
      homeDir: home,
      execPath: path.join(dir, "app", "node.exe"),
      env: {},
      realpathImpl: (p) => {
        if (p === winManagedSub) {
          return `\\\\?\\${longWinPythonDir}\\cpython-3.12.9-windows-x86_64-none`;
        }
        if (p === path.join(winManagedSub, "python.exe")) {
          return verbatimFoundPy;
        }
        return p;
      },
    });
    assert.equal(winCands[0].source, "managed");
    assert.equal(winCands[0].command, expectedNormalizedPy);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("findSuitablePython rejects Rosetta x86_64 on darwin/arm64, 32-bit x86 on win32/x64, and free-threaded builds while accepting legacy probe JSON", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-py-compat-"));
  try {
    const home = path.join(dir, "home");
    await mkdir(home, { mode: 0o700 });

    const macFound = await launcher.findSuitablePython({
      platform: "darwin",
      arch: "arm64",
      homeDir: home,
      execPath: path.join(dir, "app", "Electron"),
      env: {},
      codesignCheck: async () => ({ blocked: false, reason: "" }),
      spawnImpl: /** @type {any} */ ((cmd) => {
        if (cmd === "/opt/homebrew/bin/python3.15") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 15, 0],
                executable: cmd,
                machine: "arm64",
                gil_enabled: false,
              }) + "\n",
          });
        }
        if (cmd === "/opt/homebrew/bin/python3.14") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 14, 1],
                executable: cmd,
                machine: "x86_64",
                gil_enabled: true,
              }) + "\n",
          });
        }
        if (cmd === "/opt/homebrew/bin/python3.13") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 13, 2],
                executable: cmd,
                machine: "i386",
                gil_enabled: true,
              }) + "\n",
          });
        }
        if (cmd === "/opt/homebrew/bin/python3.12") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 12, 9],
                executable: cmd,
                machine: "arm64",
                gil_enabled: true,
              }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });
    assert.equal(macFound.executable, "/opt/homebrew/bin/python3.12");

    const winFound = await launcher.findSuitablePython({
      platform: "win32",
      arch: "x64",
      homeDir: home,
      execPath: path.join(dir, "app", "node.exe"),
      env: {},
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (cmd === "py" && args[0] === "-3.15") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 15, 0],
                executable: "C:\\Py315\\python.exe",
                machine: "x86",
                gil_enabled: true,
              }) + "\n",
          });
        }
        if (cmd === "py" && args[0] === "-3.14") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 14, 0],
                executable: "C:\\Py314\\python.exe",
                machine: "i686",
                gil_enabled: true,
              }) + "\n",
          });
        }
        if (cmd === "py" && args[0] === "-3.13") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 13, 2],
                executable: "C:\\Py313t\\python.exe",
                machine: "AMD64",
                gil_enabled: false,
              }) + "\n",
          });
        }
        if (cmd === "py" && args[0] === "-3.12") {
          return makeFakeChild({
            code: 0,
            stdout:
              JSON.stringify({
                version: [3, 12, 9],
                executable: "C:\\Py312\\python.exe",
                machine: "AMD64",
                gil_enabled: true,
              }) + "\n",
          });
        }
        return makeFakeChild({ code: 1 });
      }),
    });
    assert.equal(winFound.executable, "C:\\Py312\\python.exe");
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("bootstrapAndLaunch cleans partial venv and falls back once to managed Python when system Python fails pip or sanity import", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-system-fallback-"));
  try {
    const home = path.join(dir, "home");
    const pkgRoot = await createFakePkgRoot(dir);
    await mkdir(home, { mode: 0o700 });
    const runtimeRoot = path.join(home, ".essay-writer", "dsh-runtime");
    const sysPyHome = path.join(dir, "sys-py", "bin");
    const sysPy = path.join(sysPyHome, "python3");
    const managedPyHome = path.join(dir, "managed-py", "bin");
    const managedPy = path.join(managedPyHome, "python3");
    await mkdir(sysPyHome, { recursive: true });
    await mkdir(managedPyHome, { recursive: true });
    await writeFile(sysPy, "#!/bin/sh\n", { mode: 0o755 });
    await writeFile(managedPy, "#!/bin/sh\n", { mode: 0o755 });

    let provisionCount = 0;
    let venvAttempts = 0;
    let sawLeftoverMarkerOnRetry = false;
    let stderrBuf = "";

    const code = await launcher.bootstrapAndLaunch({
      argv: [],
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      env: {},
      findPythonImpl: async () => ({
        command: sysPy,
        prefixArgs: [],
        executable: sysPy,
        version: [3, 14, 0],
        source: "system",
      }),
      provisionPythonImpl: async () => {
        provisionCount += 1;
        return {
          command: managedPy,
          prefixArgs: [],
          executable: managedPy,
          version: [3, 12, 9],
          source: "managed",
        };
      },
      fetchImpl: /** @type {any} */ (async () => new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (args.includes("venv")) {
          venvAttempts += 1;
          const venvDir = args[args.length - 1];
          const venvBin = path.join(venvDir, "bin");
          const isManaged = cmd === managedPy;
          const base = isManaged ? managedPy : sysPy;
          const baseHome = isManaged ? managedPyHome : sysPyHome;
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          lstat(path.join(venvDir, "partial-marker"))
            .then(() => {
              if (isManaged) {
                sawLeftoverMarkerOnRetry = true;
              }
            })
            .catch(() => {})
            .then(() => mkdir(venvBin, { recursive: true }))
            .then(() => symlink(base, path.join(venvBin, "python")))
            .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${baseHome}\n`, "utf8"))
            .then(() =>
              isManaged
                ? Promise.resolve()
                : writeFile(path.join(venvDir, "partial-marker"), "broken", "utf8"),
            )
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (args.includes("pip")) {
          if (venvAttempts === 1) {
            return makeFakeChild({ code: 1, stderr: "No matching distribution for cryptography" });
          }
          if (args.includes("--no-deps")) {
            const consoleScript = path.join(path.dirname(cmd), "essay-writer");
            const child = new EventEmitter();
            child.stdout = new EventEmitter();
            child.stderr = new EventEmitter();
            child.kill = () => true;
            writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() =>
              child.emit("close", 0, null),
            );
            return child;
          }
          return makeFakeChild({ code: 0 });
        }
        if (args.includes("-c") && args[args.length - 1].includes("cryptography.hazmat.bindings._rust")) {
          return makeFakeChild({ code: 0 });
        }
        if (args.includes("essay_writer")) {
          return makeFakeChild({ code: 0 });
        }
        return makeFakeChild({ code: 1 });
      }),
      stderrWrite: (s) => {
        stderrBuf += s;
      },
    });

    assert.equal(code, 0);
    assert.equal(provisionCount, 1);
    assert.equal(venvAttempts, 2);
    assert.equal(sawLeftoverMarkerOnRetry, false);
    assert.match(stderrBuf, /Provisioning private Python 3\.12/);
    const readyData = JSON.parse(
      await readFile(path.join(runtimeRoot, `v${SYNTHETIC_VERSION}`, ".ready"), "utf8"),
    );
    assert.equal(readyData.python_executable, managedPy);
    assert.equal(readyData.python_version, "3.12.9");

    const home2 = path.join(dir, "home2");
    await mkdir(home2, { mode: 0o700 });
    let failedProvisionCalls = 0;
    await assert.rejects(
      () =>
        launcher.bootstrapAndLaunch({
          argv: [],
          pkgRoot,
          homeDir: home2,
          platform: "darwin",
          arch: "arm64",
          env: {},
          findPythonImpl: async () => ({
            command: sysPy,
            prefixArgs: [],
            executable: sysPy,
            version: [3, 14, 0],
            source: "system",
          }),
          provisionPythonImpl: async () => {
            failedProvisionCalls += 1;
            throw new Error("ESSAY_WRITER_DSH_NO_UV_DOWNLOAD is set");
          },
          fetchImpl: /** @type {any} */ (async () =>
            new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
          spawnImpl: /** @type {any} */ ((_cmd, args) => {
            if (args.includes("venv")) {
              return makeFakeChild({ code: 1, stderr: "broken system ensurepip" });
            }
            return makeFakeChild({ code: 1 });
          }),
          stderrWrite: () => {},
        }),
      (err) => {
        const msg = err instanceof Error ? err.message : String(err);
        assert.match(msg, /broken system ensurepip/);
        assert.match(msg, /ESSAY_WRITER_DSH_NO_UV_DOWNLOAD is set/);
        return true;
      },
    );
    assert.equal(failedProvisionCalls, 1);

    const home3 = path.join(dir, "home3");
    await mkdir(home3, { mode: 0o700 });
    let sanityFallbackProvisionCalls = 0;
    let sanityAttempts = 0;
    const sanityCode = await launcher.bootstrapAndLaunch({
      argv: [],
      pkgRoot,
      homeDir: home3,
      platform: "darwin",
      arch: "arm64",
      env: {},
      findPythonImpl: async () => ({
        command: sysPy,
        prefixArgs: [],
        executable: sysPy,
        version: [3, 14, 0],
        source: "system",
      }),
      provisionPythonImpl: async () => {
        sanityFallbackProvisionCalls += 1;
        return {
          command: managedPy,
          prefixArgs: [],
          executable: managedPy,
          version: [3, 12, 9],
          source: "managed",
        };
      },
      fetchImpl: /** @type {any} */ (async () =>
        new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (args.includes("venv")) {
          const venvDir = args[args.length - 1];
          const venvBin = path.join(venvDir, "bin");
          const isManaged = cmd === managedPy;
          const base = isManaged ? managedPy : sysPy;
          const baseHome = isManaged ? managedPyHome : sysPyHome;
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(venvBin, { recursive: true })
            .then(() => symlink(base, path.join(venvBin, "python")))
            .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${baseHome}\n`, "utf8"))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (args.includes("pip")) {
          if (args.includes("--no-deps")) {
            const consoleScript = path.join(path.dirname(cmd), "essay-writer");
            const child = new EventEmitter();
            child.stdout = new EventEmitter();
            child.stderr = new EventEmitter();
            child.kill = () => true;
            writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() =>
              child.emit("close", 0, null),
            );
            return child;
          }
          return makeFakeChild({ code: 0 });
        }
        if (args.includes("-c") && args[args.length - 1].includes("cryptography.hazmat.bindings._rust")) {
          sanityAttempts += 1;
          if (sanityAttempts === 1) {
            return makeFakeChild({ code: 1, stderr: "ImportError: incompatible native wheel" });
          }
          return makeFakeChild({ code: 0 });
        }
        if (args.includes("essay_writer")) {
          return makeFakeChild({ code: 0 });
        }
        return makeFakeChild({ code: 1 });
      }),
      stderrWrite: () => {},
    });
    assert.equal(sanityCode, 0);
    assert.equal(sanityFallbackProvisionCalls, 1);
    assert.equal(sanityAttempts, 2);

    const home4 = path.join(dir, "home4");
    await mkdir(home4, { mode: 0o700 });
    const runtimeRoot4 = path.join(home4, ".essay-writer", "dsh-runtime");
    let doubleFailProvisionCalls = 0;
    let doubleFailVenvCalls = 0;
    await assert.rejects(
      () =>
        launcher.bootstrapAndLaunch({
          argv: [],
          pkgRoot,
          homeDir: home4,
          platform: "darwin",
          arch: "arm64",
          env: {},
          findPythonImpl: async () => ({
            command: sysPy,
            prefixArgs: [],
            executable: sysPy,
            version: [3, 14, 0],
            source: "system",
          }),
          provisionPythonImpl: async () => {
            doubleFailProvisionCalls += 1;
            return {
              command: managedPy,
              prefixArgs: [],
              executable: managedPy,
              version: [3, 12, 9],
              source: "managed",
            };
          },
          fetchImpl: /** @type {any} */ (async () =>
            new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
          spawnImpl: /** @type {any} */ ((cmd, args) => {
            if (args.includes("venv")) {
              doubleFailVenvCalls += 1;
              const venvDir = args[args.length - 1];
              const venvBin = path.join(venvDir, "bin");
              const base = cmd === managedPy ? managedPy : sysPy;
              const baseHome = cmd === managedPy ? managedPyHome : sysPyHome;
              const child = new EventEmitter();
              child.stdout = new EventEmitter();
              child.stderr = new EventEmitter();
              child.kill = () => true;
              mkdir(venvBin, { recursive: true })
                .then(() => symlink(base, path.join(venvBin, "python")))
                .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${baseHome}\n`, "utf8"))
                .then(() => child.emit("close", 0, null));
              return child;
            }
            if (args.includes("pip")) {
              if (doubleFailVenvCalls === 1) {
                return makeFakeChild({ code: 1, stderr: "system pip ssl failure" });
              }
              return makeFakeChild({ code: 1, stderr: "managed pip proxy timeout" });
            }
            return makeFakeChild({ code: 1 });
          }),
          stderrWrite: () => {},
        }),
      (err) => {
        const msg = err instanceof Error ? err.message : String(err);
        assert.match(msg, /system pip ssl failure/);
        assert.match(msg, /managed pip proxy timeout/);
        return true;
      },
    );
    assert.equal(doubleFailProvisionCalls, 1);
    assert.equal(doubleFailVenvCalls, 2);
    const doubleFailErrJson = JSON.parse(
      await readFile(path.join(runtimeRoot4, ".install-error.json"), "utf8"),
    );
    assert.match(doubleFailErrJson.message, /system pip ssl failure/);
    assert.match(doubleFailErrJson.message, /managed pip proxy timeout/);
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("checkVenvReady fails closed on malformed/symlinked pyvenv.cfg and missing/quarantined/non-executable essay-writer console scripts", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-venv-ready-"));
  try {
    const manifest = makeValidManifest();
    const reqSha = "e".repeat(64);
    const baseHome = path.join(dir, "base-python-bin");
    await mkdir(baseHome, { recursive: true, mode: 0o700 });

    const createHealthyPosixVenv = async (name) => {
      const venvDir = path.join(dir, name);
      await mkdir(path.join(venvDir, "bin"), { recursive: true, mode: 0o700 });
      await writeFile(path.join(venvDir, "bin", "python"), "#!/bin/sh\n", { mode: 0o755 });
      await writeFile(path.join(venvDir, "bin", "essay-writer"), "#!/bin/sh\n", { mode: 0o755 });
      await writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${baseHome}\n`, { mode: 0o600 });
      await writeFile(
        path.join(venvDir, ".ready"),
        JSON.stringify({
          version: manifest.version,
          wheel_sha256: manifest.wheel_sha256,
          requirements_sha256: reqSha,
        }),
        { mode: 0o600 },
      );
      return venvDir;
    };

    const healthyPosix = await createHealthyPosixVenv("healthy-posix");
    const okPosix = await launcher.checkVenvReady(healthyPosix, manifest, reqSha, {
      platform: "darwin",
    });
    assert.equal(okPosix.ready, true);
    assert.equal(okPosix.venvPython, path.join(healthyPosix, "bin", "python"));

    const emptyCfg = await createHealthyPosixVenv("empty-cfg");
    await writeFile(path.join(emptyCfg, "pyvenv.cfg"), "", { mode: 0o600 });
    assert.deepEqual(
      await launcher.checkVenvReady(emptyCfg, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    const noHomeCfg = await createHealthyPosixVenv("no-home-cfg");
    await writeFile(
      path.join(noHomeCfg, "pyvenv.cfg"),
      "home =\ninclude-system-site-packages = false\n",
      { mode: 0o600 },
    );
    assert.deepEqual(
      await launcher.checkVenvReady(noHomeCfg, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    const missingCfg = await createHealthyPosixVenv("missing-cfg");
    await rm(path.join(missingCfg, "pyvenv.cfg"));
    assert.deepEqual(
      await launcher.checkVenvReady(missingCfg, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    const symCfg = await createHealthyPosixVenv("sym-cfg");
    const outsideCfg = path.join(dir, "outside-pyvenv.cfg");
    await writeFile(outsideCfg, `home = ${baseHome}\n`, { mode: 0o600 });
    await rm(path.join(symCfg, "pyvenv.cfg"));
    await symlink(outsideCfg, path.join(symCfg, "pyvenv.cfg"));
    assert.deepEqual(
      await launcher.checkVenvReady(symCfg, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    const missingHomeDirCfg = await createHealthyPosixVenv("missing-home-dir");
    await writeFile(
      path.join(missingHomeDirCfg, "pyvenv.cfg"),
      `home = ${path.join(dir, "deleted-python-home")}\n`,
      { mode: 0o600 },
    );
    assert.deepEqual(
      await launcher.checkVenvReady(missingHomeDirCfg, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    const missingScript = await createHealthyPosixVenv("missing-script");
    await rm(path.join(missingScript, "bin", "essay-writer"));
    assert.deepEqual(
      await launcher.checkVenvReady(missingScript, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    const symScript = await createHealthyPosixVenv("sym-script");
    const outsideBin = path.join(dir, "outside-essay-writer");
    await writeFile(outsideBin, "#!/bin/sh\n", { mode: 0o755 });
    await rm(path.join(symScript, "bin", "essay-writer"));
    await symlink(outsideBin, path.join(symScript, "bin", "essay-writer"));
    assert.deepEqual(
      await launcher.checkVenvReady(symScript, manifest, reqSha, { platform: "darwin" }),
      { ready: false },
    );

    if (process.platform !== "win32") {
      const umask0002Venv = await createHealthyPosixVenv("umask-0002");
      await chmod(umask0002Venv, 0o700);
      await chmod(path.join(umask0002Venv, "pyvenv.cfg"), 0o664);
      await chmod(path.join(umask0002Venv, "bin", "essay-writer"), 0o775);
      const okUmask0002 = await launcher.checkVenvReady(umask0002Venv, manifest, reqSha, {
        platform: "linux",
      });
      assert.equal(okUmask0002.ready, true);

      const nonExecScript = await createHealthyPosixVenv("non-exec-script");
      await chmod(path.join(nonExecScript, "bin", "essay-writer"), 0o644);
      assert.deepEqual(
        await launcher.checkVenvReady(nonExecScript, manifest, reqSha, { platform: "darwin" }),
        { ready: false },
      );

      const writableCfg = await createHealthyPosixVenv("writable-cfg");
      await chmod(path.join(writableCfg, "pyvenv.cfg"), 0o666);
      try {
        assert.deepEqual(
          await launcher.checkVenvReady(writableCfg, manifest, reqSha, { platform: "darwin" }),
          { ready: false },
        );
      } finally {
        await chmod(path.join(writableCfg, "pyvenv.cfg"), 0o600);
      }

      const worldWritableScript = await createHealthyPosixVenv("world-writable-script");
      await chmod(path.join(worldWritableScript, "bin", "essay-writer"), 0o777);
      try {
        assert.deepEqual(
          await launcher.checkVenvReady(worldWritableScript, manifest, reqSha, {
            platform: "linux",
          }),
          { ready: false },
        );
      } finally {
        await chmod(path.join(worldWritableScript, "bin", "essay-writer"), 0o755);
      }
    }

    const winVenv = path.join(dir, "healthy-win");
    await mkdir(path.join(winVenv, "Scripts"), { recursive: true, mode: 0o700 });
    await writeFile(path.join(winVenv, "Scripts", "python.exe"), "MZ", "utf8");
    await writeFile(path.join(winVenv, "Scripts", "essay-writer.exe"), "MZ", "utf8");
    await writeFile(path.join(winVenv, "pyvenv.cfg"), `home = ${baseHome}\r\n`, "utf8");
    await writeFile(
      path.join(winVenv, ".ready"),
      JSON.stringify({
        version: manifest.version,
        wheel_sha256: manifest.wheel_sha256,
        requirements_sha256: reqSha,
      }),
      "utf8",
    );
    assert.equal(
      (await launcher.checkVenvReady(winVenv, manifest, reqSha, { platform: "win32" })).ready,
      true,
    );
    await rm(path.join(winVenv, "Scripts", "essay-writer.exe"));
    assert.deepEqual(
      await launcher.checkVenvReady(winVenv, manifest, reqSha, { platform: "win32" }),
      { ready: false },
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("cleanupOrphanedStagingDirs removes dead/stale staging dirs, spares active/live dirs, and never follows symlinks", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-orphan-staging-"));
  try {
    const runtimeRoot = path.join(dir, "dsh-runtime");
    await mkdir(runtimeRoot, { mode: 0o700 });
    const now = 5_000_000;

    const deadStaging = path.join(runtimeRoot, ".staging-999999-abcdef012345");
    const deadUvStaging = path.join(runtimeRoot, ".uv-staging-999998-abcdef012345");
    const liveFreshStaging = path.join(runtimeRoot, ".staging-4242-abcdef012345");
    const liveStaleStaging = path.join(runtimeRoot, ".uv-staging-4242-feedface0123");
    const activeStaging = path.join(runtimeRoot, ".staging-999997-abcdef012346");
    const regularFile = path.join(runtimeRoot, ".staging-999996-f11e01234567");
    const outsideDir = path.join(dir, "outside-staging-target");
    const symlinkDecoy = path.join(runtimeRoot, ".staging-999999-abcdef");

    await mkdir(deadStaging, { mode: 0o700 });
    await mkdir(deadUvStaging, { mode: 0o700 });
    await mkdir(liveFreshStaging, { mode: 0o700 });
    await mkdir(liveStaleStaging, { mode: 0o700 });
    await mkdir(activeStaging, { mode: 0o700 });
    await mkdir(outsideDir, { mode: 0o700 });
    await writeFile(regularFile, "keep-file", "utf8");
    await writeFile(path.join(outsideDir, "keep.txt"), "do-not-delete", "utf8");
    await symlink(outsideDir, symlinkDecoy);

    const freshDate = new Date(now - 10_000);
    const staleDate = new Date(now - launcher.LOCK_STALE_MS - 1_000);
    await utimes(deadStaging, freshDate, freshDate);
    await utimes(deadUvStaging, freshDate, freshDate);
    await utimes(liveFreshStaging, freshDate, freshDate);
    await utimes(liveStaleStaging, staleDate, staleDate);
    await utimes(activeStaging, staleDate, staleDate);

    const killFn = (pid) => {
      if (pid === 4242) {
        return true;
      }
      const err = new Error("No such process");
      /** @type {any} */ (err).code = "ESRCH";
      throw err;
    };

    await launcher.cleanupOrphanedStagingDirs(runtimeRoot, {
      activeStagingName: ".staging-999997-abcdef012346",
      nowFn: () => now,
      killFn,
    });

    await assert.rejects(() => lstat(deadStaging), { code: "ENOENT" });
    await assert.rejects(() => lstat(deadUvStaging), { code: "ENOENT" });
    await assert.rejects(() => lstat(liveStaleStaging), { code: "ENOENT" });
    assert.equal((await lstat(liveFreshStaging)).isDirectory(), true);
    assert.equal((await lstat(activeStaging)).isDirectory(), true);
    assert.equal((await lstat(regularFile)).isFile(), true);
    assert.equal((await lstat(symlinkDecoy)).isSymbolicLink(), true);
    assert.equal(await readFile(path.join(outsideDir, "keep.txt"), "utf8"), "do-not-delete");

    const home = path.join(dir, "home");
    const pkgRoot = await createFakePkgRoot(dir);
    await mkdir(home, { mode: 0o700 });
    const lockedRoot = await launcher.ensureConfinedDir(home, [".essay-writer", "dsh-runtime"]);
    const orphanedBeforeLock = path.join(lockedRoot, ".uv-staging-999995-dead01234567");
    await mkdir(orphanedBeforeLock, { mode: 0o700 });
    await assert.rejects(
      () =>
        launcher.bootstrapAndLaunch({
          argv: [],
          pkgRoot,
          homeDir: home,
          platform: "darwin",
          arch: "arm64",
          env: {},
          killFn,
          findPythonImpl: async () => {
            throw new Error("boom");
          },
          provisionPythonImpl: async () => {
            throw new Error("no-uv");
          },
          stderrWrite: () => {},
        }),
      /no-uv/,
    );
    await assert.rejects(() => lstat(orphanedBeforeLock), { code: "ENOENT" });
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("cleanupOldRuntimeVersions defaults to keepPrevious=2, preserves preserveDirNames and .pinned baselines, refuses symlink .pinned, and launcher error messages are host-neutral", async () => {
  assert.equal(launcher.LOCK_WAIT_TIMEOUT_MS, 170_000);

  const dir = await mkdtemp(path.join(tmpdir(), "dsh-retention-"));
  try {
    const runtimeRoot = path.join(dir, "dsh-runtime");
    await mkdir(runtimeRoot, { mode: 0o700 });

    const dirs = [
      ["v0.6.0", 1_000],
      ["v0.7.0", 2_000],
      ["v0.8.0", 3_000],
      ["v0.9.0", 4_000],
      ["v1.0.0", 5_000],
      ["v1.1.0", 6_000],
      ["v1.2.0", 7_000],
    ];
    for (const [name, ts] of dirs) {
      const p = path.join(runtimeRoot, name);
      await mkdir(p, { mode: 0o700 });
      await utimes(p, new Date(ts), new Date(ts));
    }

    const outsidePin = path.join(dir, "outside-pin");
    await writeFile(outsidePin, "pin", "utf8");
    await symlink(outsidePin, path.join(runtimeRoot, "v0.6.0", ".pinned"));
    await utimes(path.join(runtimeRoot, "v0.6.0"), new Date(1_000), new Date(1_000));
    await writeFile(path.join(runtimeRoot, "v0.7.0", ".pinned"), "baseline\n", "utf8");
    await utimes(path.join(runtimeRoot, "v0.7.0"), new Date(2_000), new Date(2_000));
    const deadStaging = path.join(runtimeRoot, ".staging-999999-dead01234567");
    await mkdir(deadStaging, { mode: 0o700 });

    await launcher.cleanupOldRuntimeVersions(runtimeRoot, "v1.2.0", {
      preserveDirNames: ["v0.8.0"],
      killFn: () => {
        const err = new Error("No such process");
        /** @type {any} */ (err).code = "ESRCH";
        throw err;
      },
    });

    assert.equal((await lstat(path.join(runtimeRoot, "v1.2.0"))).isDirectory(), true);
    assert.equal((await lstat(path.join(runtimeRoot, "v1.1.0"))).isDirectory(), true);
    assert.equal((await lstat(path.join(runtimeRoot, "v1.0.0"))).isDirectory(), true);
    assert.equal((await lstat(path.join(runtimeRoot, "v0.8.0"))).isDirectory(), true);
    assert.equal((await lstat(path.join(runtimeRoot, "v0.7.0"))).isDirectory(), true);
    await assert.rejects(() => lstat(path.join(runtimeRoot, "v0.9.0")), { code: "ENOENT" });
    await assert.rejects(() => lstat(path.join(runtimeRoot, "v0.6.0")), { code: "ENOENT" });
    assert.equal(await readFile(outsidePin, "utf8"), "pin");
    await assert.rejects(() => lstat(deadStaging), { code: "ENOENT" });

    let now = 1_000_000;
    const lockPath = path.join(runtimeRoot, ".install.lock");
    await writeFile(
      lockPath,
      JSON.stringify({ pid: 4242, startedAtMs: now - 100, nonce: "live" }) + "\n",
      "utf8",
    );
    await assert.rejects(
      () =>
        launcher.acquireInstallLock(runtimeRoot, {
          expected: {
            version: SYNTHETIC_VERSION,
            wheel_sha256: SYNTHETIC_WHEEL_SHA256,
            requirements_sha256: "f".repeat(64),
          },
          checkReady: async () => ({ ready: false }),
          nowFn: () => now,
          killFn: () => true,
          waitTimeoutMs: 50,
          pollIntervalMs: 10,
          sleepFn: async () => {
            now += 60;
          },
        }),
      (err) => {
        const msg = err instanceof Error ? err.message : String(err);
        assert.equal(
          msg,
          "Timed out waiting for another Essay Writer runtime bootstrap to finish. Restart the app or remove ~/.essay-writer/dsh-runtime/.install.lock if no install is running.",
        );
        assert.equal(msg.includes("DeepSeek Harness"), false);
        return true;
      },
    );

    await assert.rejects(
      () =>
        launcher.findSuitablePython({
          platform: "linux",
          arch: "x64",
          homeDir: path.join(dir, "empty-home"),
          execPath: path.join(dir, "app", "node"),
          env: {},
          spawnImpl: /** @type {any} */ (() => makeFakeChild({ code: 1 })),
        }),
      (err) => {
        const msg = err instanceof Error ? err.message : String(err);
        assert.equal(
          msg,
          "No suitable Python 3.12+ interpreter (with venv and ensurepip) was found. Install Python 3.12+ or update the host app to include a compatible Python runtime.",
        );
        assert.equal(msg.includes("DeepSeek Harness"), false);
        return true;
      },
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("prefetchCampCiteCli is fail-soft on offline/errors, never writes stdout, and returns parsed verified status", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-camp-cite-prefetch-"));
  const stdoutChunks = [];
  const origStdoutWrite = process.stdout.write.bind(process.stdout);
  process.stdout.write = /** @type {any} */ ((chunk) => {
    stdoutChunks.push(String(chunk));
    return true;
  });
  try {
    const runtimeRoot = path.join(dir, "runtime");
    await mkdir(runtimeRoot, { mode: 0o700 });
    const env = launcher.buildBootstrapEnv({}, "darwin");

    const okResult = await launcher.prefetchCampCiteCli("/fake/python", runtimeRoot, env, {
      platform: "darwin",
      spawnImpl: /** @type {any} */ ((_cmd, args) => {
        assert.equal(args[0], "-P");
        assert.equal(args[1], "-c");
        assert.equal(args[2], launcher.CAMP_CITE_PREFETCH_CODE);
        return makeFakeChild({
          code: 0,
          stdout: JSON.stringify({ ok: true, status: "verified", message: "camp-cite-cli verified" }) + "\n",
        });
      }),
    });
    assert.equal(okResult.ok, true);
    assert.equal(okResult.status, "verified");

    let stderrBuf = "";
    const offlineResult = await launcher.prefetchCampCiteCli("/fake/python", runtimeRoot, env, {
      platform: "darwin",
      stderrWrite: (s) => {
        stderrBuf += s;
      },
      spawnImpl: /** @type {any} */ (() =>
        makeFakeChild({
          code: 0,
          stdout:
            JSON.stringify({
              ok: false,
              status: "error",
              message: "Could not download camp-cite-cli v0.1.0: offline",
            }) + "\n",
        })),
    });
    assert.equal(offlineResult.ok, false);
    assert.equal(offlineResult.status, "error");
    assert.match(stderrBuf, /Warning: Could not download camp-cite-cli/);

    let crashStderr = "";
    const crashResult = await launcher.prefetchCampCiteCli("/fake/python", runtimeRoot, env, {
      platform: "darwin",
      stderrWrite: (s) => {
        crashStderr += s;
      },
      spawnImpl: /** @type {any} */ (() => makeFakeChild({ code: 1, stderr: "network error" })),
    });
    assert.equal(crashResult.ok, false);
    assert.equal(crashResult.status, "warning");
    assert.match(crashStderr, /Startup will continue/);
    assert.deepEqual(stdoutChunks, [], "prefetchCampCiteCli must never write to stdout");
  } finally {
    process.stdout.write = origStdoutWrite;
    await rm(dir, { recursive: true, force: true });
  }
});

test("bootstrapAndLaunch prefers private Python on uv-supported platforms and falls back to system Python only on opt-out or unsupported hosts", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-priv-first-"));
  try {
    const pkgRoot = await createFakePkgRoot(dir);

    assert.equal(
      await launcher.canAutoProvisionPrivatePython({ platform: "darwin", arch: "arm64", env: {} }),
      true,
    );
    assert.equal(
      await launcher.canAutoProvisionPrivatePython({ platform: "win32", arch: "x64", env: {} }),
      true,
    );
    assert.equal(
      await launcher.canAutoProvisionPrivatePython({
        platform: "linux",
        arch: "x64",
        env: {},
        detectMusl: () => false,
      }),
      true,
    );
    assert.equal(
      await launcher.canAutoProvisionPrivatePython({
        platform: "darwin",
        arch: "arm64",
        env: { ESSAY_WRITER_DSH_NO_UV_DOWNLOAD: "1" },
      }),
      false,
    );
    assert.equal(
      await launcher.canAutoProvisionPrivatePython({ platform: "darwin", arch: "x64", env: {} }),
      false,
    );
    assert.equal(
      await launcher.canAutoProvisionPrivatePython({
        platform: "linux",
        arch: "x64",
        env: {},
        detectMusl: () => true,
      }),
      false,
    );

    const noSysCands = await launcher.discoverPythonCandidates({
      platform: "darwin",
      homeDir: path.join(dir, "empty-home"),
      execPath: path.join(dir, "app", "Electron"),
      env: {},
      includeSystem: false,
    });
    assert.equal(
      noSysCands.some((c) => c.source === "system"),
      false,
      "includeSystem: false must exclude all system Python candidates",
    );

    const makeInstallSpawn = (basePy, basePyHome, onProbe) => (cmd, args) => {
      if (args.includes("-c") && args[args.length - 1].includes("ensurepip")) {
        onProbe?.(cmd);
        return makeFakeChild({
          code: 0,
          stdout: JSON.stringify({ version: [3, 12, 9], executable: basePy }) + "\n",
        });
      }
      if (args.includes("venv")) {
        const venvDir = args[args.length - 1];
        const venvBin = path.join(venvDir, "bin");
        const child = new EventEmitter();
        child.stdout = new EventEmitter();
        child.stderr = new EventEmitter();
        child.kill = () => true;
        mkdir(venvBin, { recursive: true })
          .then(() => symlink(basePy, path.join(venvBin, "python")))
          .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${basePyHome}\n`, "utf8"))
          .then(() => child.emit("close", 0, null));
        return child;
      }
      if (args.includes("pip")) {
        if (args.includes("--no-deps")) {
          const consoleScript = path.join(path.dirname(cmd), "essay-writer");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() =>
            child.emit("close", 0, null),
          );
          return child;
        }
        return makeFakeChild({ code: 0 });
      }
      if (args.includes("-c") && args[args.length - 1].includes("cryptography.hazmat.bindings._rust")) {
        return makeFakeChild({ code: 0 });
      }
      if (args.includes("essay_writer")) {
        return makeFakeChild({ code: 0 });
      }
      return makeFakeChild({ code: 1 });
    };

    // 1. Supported platform (darwin/arm64) with no private Python skips system Python and provisions private Python.
    const home1 = path.join(dir, "home-supported");
    const privPyHome1 = path.join(dir, "priv-py-1", "bin");
    const privPy1 = path.join(privPyHome1, "python3");
    await mkdir(home1, { mode: 0o700 });
    await mkdir(privPyHome1, { recursive: true });
    await writeFile(privPy1, "#!/bin/sh\n", { mode: 0o755 });
    let provisioned1 = 0;
    /** @type {string[]} */
    const probed1 = [];
    const code1 = await launcher.bootstrapAndLaunch({
      argv: [],
      pkgRoot,
      homeDir: home1,
      platform: "darwin",
      arch: "arm64",
      execPath: path.join(dir, "app", "Electron"),
      env: {},
      provisionPythonImpl: async () => {
        provisioned1 += 1;
        return {
          command: privPy1,
          prefixArgs: [],
          executable: privPy1,
          version: [3, 12, 9],
          source: "managed",
        };
      },
      fetchImpl: /** @type {any} */ (async () =>
        new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
      spawnImpl: /** @type {any} */ (makeInstallSpawn(privPy1, privPyHome1, (c) => probed1.push(c))),
      stderrWrite: () => {},
    });
    assert.equal(code1, 0);
    assert.equal(provisioned1, 1);
    assert.deepEqual(probed1, [], "must not probe system Python when private provisioning is available");

    // 2. Supported platform with existing private Python reuses it without calling provisionPythonImpl.
    const home2 = path.join(dir, "home-existing-priv");
    const managedDir2 = path.join(
      home2,
      ".essay-writer",
      "dsh-runtime",
      "python",
      "cpython-3.12.9-macos-aarch64-none",
    );
    const managedBin2 = path.join(managedDir2, "bin");
    const managedPy2 = path.join(managedBin2, "python3");
    await mkdir(home2, { mode: 0o700 });
    await mkdir(path.join(home2, ".essay-writer"), { mode: 0o700 });
    await mkdir(path.join(home2, ".essay-writer", "dsh-runtime"), { mode: 0o700 });
    await mkdir(path.join(home2, ".essay-writer", "dsh-runtime", "python"), { mode: 0o700 });
    await mkdir(managedDir2, { mode: 0o700 });
    await mkdir(managedBin2, { mode: 0o700 });
    await writeFile(managedPy2, "#!/bin/sh\n", { mode: 0o755 });
    let provisioned2 = 0;
    const code2 = await launcher.bootstrapAndLaunch({
      argv: [],
      pkgRoot,
      homeDir: home2,
      platform: "darwin",
      arch: "arm64",
      execPath: path.join(dir, "app", "Electron"),
      env: {},
      provisionPythonImpl: async () => {
        provisioned2 += 1;
        throw new Error("must not provision when managed private Python already exists");
      },
      fetchImpl: /** @type {any} */ (async () =>
        new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
      spawnImpl: /** @type {any} */ (makeInstallSpawn(managedPy2, managedBin2)),
      stderrWrite: () => {},
    });
    assert.equal(code2, 0);
    assert.equal(provisioned2, 0);

    // 3. Opt-out (ESSAY_WRITER_DSH_NO_UV_DOWNLOAD=1) and musl Linux fall back to system Python.
    for (const fallbackCase of [
      {
        name: "opt-out",
        platform: "darwin",
        arch: "arm64",
        env: { ESSAY_WRITER_DSH_NO_UV_DOWNLOAD: "1" },
        detectMusl: undefined,
      },
      {
        name: "musl-linux",
        platform: "linux",
        arch: "x64",
        env: {},
        detectMusl: () => true,
      },
    ]) {
      const fbHome = path.join(dir, `home-${fallbackCase.name}`);
      const sysPyHome = path.join(dir, `sys-py-${fallbackCase.name}`, "bin");
      const sysPy = path.join(sysPyHome, "python3");
      await mkdir(fbHome, { mode: 0o700 });
      await mkdir(sysPyHome, { recursive: true });
      await writeFile(sysPy, "#!/bin/sh\n", { mode: 0o755 });
      let fbProvisioned = 0;
      /** @type {string[]} */
      const fbProbed = [];
      const fbCode = await launcher.bootstrapAndLaunch({
        argv: [],
        pkgRoot,
        homeDir: fbHome,
        platform: fallbackCase.platform,
        arch: fallbackCase.arch,
        execPath: path.join(dir, "app", "Electron"),
        env: fallbackCase.env,
        detectMusl: fallbackCase.detectMusl,
        provisionPythonImpl: async () => {
          fbProvisioned += 1;
          throw new Error(`must not provision for ${fallbackCase.name}`);
        },
        fetchImpl: /** @type {any} */ (async () =>
          new Response(SYNTHETIC_WHEEL_BYTES, { status: 200 })),
        spawnImpl: /** @type {any} */ (makeInstallSpawn(sysPy, sysPyHome, (c) => fbProbed.push(c))),
        stderrWrite: () => {},
      });
      assert.equal(fbCode, 0, `${fallbackCase.name} should succeed via system Python`);
      assert.equal(fbProvisioned, 0, `${fallbackCase.name} must not call provisionPythonImpl`);
      assert.ok(fbProbed.length >= 1, `${fallbackCase.name} must probe system Python`);
    }
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("installRuntimeOnly provisions isolated runtimeDirSegments/versionDirName with preserveDirNames, never spawns MCP server, and reuses ready venvs", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-install-only-"));
  try {
    const home = path.join(dir, "home");
    await mkdir(home, { mode: 0o700 });

    const desktopVersion = "0.26.0";
    const desktopWheelBytes = new TextEncoder().encode("PK\x03\x04fake-essay-writer-wheel-0.26.0");
    const desktopWheelSha256 = launcher.sha256Hex(desktopWheelBytes);
    const desktopWheelFilename = `essay_writer-${desktopVersion}-py3-none-any.whl`;
    const desktopWheelUrl = `https://github.com/4zhmv6zvj2-afk/essay-writer/releases/download/v${desktopVersion}/${desktopWheelFilename}`;
    const pkgRoot = await createFakePkgRoot(dir, {
      manifest: {
        version: desktopVersion,
        wheel_filename: desktopWheelFilename,
        wheel_sha256: desktopWheelSha256,
        wheel_url: desktopWheelUrl,
      },
    });

    const desktopSegments = [".essay-writer", "desktop-runtime"];
    const versionDirName = `v${desktopVersion}-darwin-arm64`;
    const desktopRoot = await launcher.ensureConfinedDir(home, desktopSegments);

    const managedPyDir = path.join(desktopRoot, "python", "cpython-3.12.14-macos-aarch64-none");
    const managedPyBin = path.join(managedPyDir, "bin");
    const managedPy = path.join(managedPyBin, "python3");
    await mkdir(path.join(desktopRoot, "python"), { mode: 0o700 });
    await mkdir(managedPyDir, { mode: 0o700 });
    await mkdir(managedPyBin, { mode: 0o700 });
    await writeFile(managedPy, "#!/bin/sh\n", { mode: 0o755 });

    const oldVersions = [
      ["v0.22.0-darwin-arm64", 1_000],
      ["v0.23.0-darwin-arm64", 2_000],
      ["v0.24.0-darwin-arm64", 3_000],
      ["v0.25.0-darwin-arm64", 4_000],
      ["v0.25.1-darwin-arm64", 5_000],
    ];
    for (const [name, ts] of oldVersions) {
      const p = path.join(desktopRoot, name);
      await mkdir(p, { mode: 0o700 });
      await utimes(p, new Date(ts), new Date(ts));
    }

    /** @type {Array<{ cmd: string, args: string[], opts: any }>} */
    const spawnCalls = [];
    let fetchCount = 0;

    const fakeSpawn = (cmd, args, opts) => {
      spawnCalls.push({ cmd, args: [...args], opts });
      if (args.includes("-c") && args[args.length - 1].includes("ensurepip")) {
        assert.equal(cmd, managedPy, "must discover managed Python inside desktop-runtime/python");
        return makeFakeChild({
          code: 0,
          stdout: JSON.stringify({ version: [3, 12, 14], executable: managedPy }) + "\n",
        });
      }
      if (args.includes("venv")) {
        const venvDir = args[args.length - 1];
        assert.equal(venvDir, path.join(desktopRoot, versionDirName));
        const venvBin = path.join(venvDir, "bin");
        const child = new EventEmitter();
        child.stdout = new EventEmitter();
        child.stderr = new EventEmitter();
        child.kill = () => true;
        mkdir(venvBin, { recursive: true })
          .then(() => symlink(managedPy, path.join(venvBin, "python")))
          .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${managedPyBin}\n`, "utf8"))
          .then(() => child.emit("close", 0, null));
        return child;
      }
      if (args.includes("pip")) {
        if (args.includes("--no-deps")) {
          const consoleScript = path.join(path.dirname(cmd), "essay-writer");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() =>
            child.emit("close", 0, null),
          );
          return child;
        }
        return makeFakeChild({ code: 0 });
      }
      if (args.includes("-c") && args[args.length - 1].includes("cryptography.hazmat.bindings._rust")) {
        return makeFakeChild({ code: 0 });
      }
      if (args.includes("-c") && args[args.length - 1].includes("ensure_camp_cite_cli")) {
        return makeFakeChild({
          code: 0,
          stdout: JSON.stringify({ ok: true, status: "verified", message: "ok" }) + "\n",
        });
      }
      throw new Error(`Unexpected spawn in installRuntimeOnly: ${cmd} ${args.join(" ")}`);
    };

    const result = await launcher.installRuntimeOnly({
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      runtimeDirSegments: desktopSegments,
      versionDirName,
      preserveDirNames: new Set(["v0.24.0-darwin-arm64", versionDirName]),
      env: {},
      fetchImpl: /** @type {any} */ (async (url) => {
        fetchCount += 1;
        assert.equal(String(url), desktopWheelUrl);
        return new Response(desktopWheelBytes, { status: 200 });
      }),
      spawnImpl: /** @type {any} */ (fakeSpawn),
      stderrWrite: () => {},
    });

    const expectedVenvDir = path.join(desktopRoot, versionDirName);
    assert.deepEqual(result, {
      runtimeRoot: desktopRoot,
      venvDir: expectedVenvDir,
      venvPython: launcher.getVenvPythonPath(expectedVenvDir, "darwin"),
      executable: launcher.getVenvConsoleScriptPath(expectedVenvDir, "darwin"),
      version: desktopVersion,
      versionDirName,
      installed: true,
    });
    assert.equal(fetchCount, 1);
    assert.equal(
      spawnCalls.some((c) => c.args.includes("essay_writer")),
      false,
      "installRuntimeOnly must never launch the MCP server",
    );
    await assert.rejects(
      () => lstat(path.join(home, ".essay-writer", "dsh-runtime")),
      { code: "ENOENT" },
      "isolated desktop-runtime install must not create dsh-runtime",
    );

    // Retention check: current + preserved v0.24.0 + 2 newest unpinned (v0.25.1, v0.25.0) kept; older removed.
    assert.equal((await lstat(expectedVenvDir)).isDirectory(), true);
    assert.equal((await lstat(path.join(desktopRoot, "v0.24.0-darwin-arm64"))).isDirectory(), true);
    assert.equal((await lstat(path.join(desktopRoot, "v0.25.1-darwin-arm64"))).isDirectory(), true);
    assert.equal((await lstat(path.join(desktopRoot, "v0.25.0-darwin-arm64"))).isDirectory(), true);
    await assert.rejects(() => lstat(path.join(desktopRoot, "v0.22.0-darwin-arm64")), { code: "ENOENT" });
    await assert.rejects(() => lstat(path.join(desktopRoot, "v0.23.0-darwin-arm64")), { code: "ENOENT" });

    // Fast-path reuse returns installed: false with zero fetch or spawn calls.
    spawnCalls.length = 0;
    const reused = await launcher.installRuntimeOnly({
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      runtimeDirSegments: desktopSegments,
      versionDirName,
      preserveDirNames: ["v0.24.0-darwin-arm64"],
      env: {},
      fetchImpl: /** @type {any} */ (() => {
        throw new Error("fast path must not fetch");
      }),
      spawnImpl: /** @type {any} */ (() => {
        throw new Error("fast path must not spawn");
      }),
      stderrWrite: () => {},
    });
    assert.deepEqual(reused, {
      runtimeRoot: desktopRoot,
      venvDir: expectedVenvDir,
      venvPython: launcher.getVenvPythonPath(expectedVenvDir, "darwin"),
      executable: launcher.getVenvConsoleScriptPath(expectedVenvDir, "darwin"),
      version: desktopVersion,
      versionDirName,
      installed: false,
    });
    assert.equal(spawnCalls.length, 0);

    // Windows layout returns Scripts/python.exe and Scripts/essay-writer.exe.
    const winHome = path.join(dir, "win-home");
    await mkdir(winHome, { mode: 0o700 });
    const winVersionDir = `v${desktopVersion}-win32-x64`;
    const winBaseHome = path.join(dir, "win-base-py");
    const winBasePy = path.join(winBaseHome, "python.exe");
    await mkdir(winBaseHome, { recursive: true });
    await writeFile(winBasePy, "MZ", "utf8");
    const winRes = await launcher.installRuntimeOnly({
      pkgRoot,
      homeDir: winHome,
      platform: "win32",
      arch: "x64",
      runtimeDirSegments: desktopSegments,
      versionDirName: winVersionDir,
      env: {},
      findPythonImpl: async () => ({
        command: winBasePy,
        prefixArgs: [],
        executable: winBasePy,
        version: [3, 12, 9],
        source: "managed",
      }),
      fetchImpl: /** @type {any} */ (async () => new Response(desktopWheelBytes, { status: 200 })),
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (args.includes("venv")) {
          const venvDir = args[args.length - 1];
          const scriptsDir = path.join(venvDir, "Scripts");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(scriptsDir, { recursive: true })
            .then(() => writeFile(path.join(scriptsDir, "python.exe"), "MZ", "utf8"))
            .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${winBaseHome}\r\n`, "utf8"))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (args.includes("pip") && args.includes("--no-deps")) {
          const consoleScript = path.join(path.dirname(cmd), "essay-writer.exe");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(consoleScript, "MZ", "utf8").then(() => child.emit("close", 0, null));
          return child;
        }
        return makeFakeChild({ code: 0 });
      }),
      stderrWrite: () => {},
    });
    const expectedWinVenvDir = path.join(winHome, ".essay-writer", "desktop-runtime", winVersionDir);
    assert.deepEqual(winRes, {
      runtimeRoot: path.join(winHome, ".essay-writer", "desktop-runtime"),
      venvDir: expectedWinVenvDir,
      venvPython: path.join(expectedWinVenvDir, "Scripts", "python.exe"),
      executable: path.join(expectedWinVenvDir, "Scripts", "essay-writer.exe"),
      version: desktopVersion,
      versionDirName: winVersionDir,
      installed: true,
    });

    // Omitting runtimeDirSegments and versionDirName defaults to ~/.essay-writer/dsh-runtime/v<version>.
    const defaultHome = path.join(dir, "default-home");
    await mkdir(defaultHome, { mode: 0o700 });
    const defaultRes = await launcher.installRuntimeOnly({
      pkgRoot,
      homeDir: defaultHome,
      platform: "darwin",
      arch: "arm64",
      env: {},
      findPythonImpl: async () => ({
        command: managedPy,
        prefixArgs: [],
        executable: managedPy,
        version: [3, 12, 14],
        source: "managed",
      }),
      fetchImpl: /** @type {any} */ (async () => new Response(desktopWheelBytes, { status: 200 })),
      spawnImpl: /** @type {any} */ ((cmd, args) => {
        if (args.includes("venv")) {
          const venvDir = args[args.length - 1];
          const venvBin = path.join(venvDir, "bin");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(venvBin, { recursive: true })
            .then(() => symlink(managedPy, path.join(venvBin, "python")))
            .then(() => writeFile(path.join(venvDir, "pyvenv.cfg"), `home = ${managedPyBin}\n`, "utf8"))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (args.includes("pip") && args.includes("--no-deps")) {
          const consoleScript = path.join(path.dirname(cmd), "essay-writer");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          writeFile(consoleScript, "#!/bin/sh\n", { mode: 0o755 }).then(() =>
            child.emit("close", 0, null),
          );
          return child;
        }
        return makeFakeChild({ code: 0 });
      }),
      stderrWrite: () => {},
    });
    const expectedDefaultRoot = path.join(defaultHome, ".essay-writer", "dsh-runtime");
    const expectedDefaultVenvDir = path.join(expectedDefaultRoot, `v${desktopVersion}`);
    assert.deepEqual(defaultRes, {
      runtimeRoot: expectedDefaultRoot,
      venvDir: expectedDefaultVenvDir,
      venvPython: launcher.getVenvPythonPath(expectedDefaultVenvDir, "darwin"),
      executable: launcher.getVenvConsoleScriptPath(expectedDefaultVenvDir, "darwin"),
      version: desktopVersion,
      versionDirName: `v${desktopVersion}`,
      installed: true,
    });
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("provisionPrivatePythonWithUv and discoverPythonCandidates respect custom runtimeDirSegments without leaking into dsh-runtime", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-isolated-uv-"));
  try {
    const home = path.join(dir, "home");
    await mkdir(home, { mode: 0o700 });
    const desktopSegments = [".essay-writer", "desktop-runtime"];
    const desktopRoot = path.join(home, ...desktopSegments);

    // Plant a managed Python in dsh-runtime to verify desktop-runtime discovery stays isolated.
    const dshPyDir = path.join(
      home,
      ".essay-writer",
      "dsh-runtime",
      "python",
      "cpython-3.12.14-macos-aarch64-none",
      "bin",
    );
    await mkdir(dshPyDir, { recursive: true, mode: 0o700 });
    const dshPy = path.join(dshPyDir, "python3");
    await writeFile(dshPy, "#!/bin/sh\n", { mode: 0o755 });

    const beforeCandidates = await launcher.discoverPythonCandidates({
      platform: "darwin",
      homeDir: home,
      runtimeDirSegments: desktopSegments,
      execPath: path.join(dir, "app", "Electron"),
      env: {},
      includeSystem: false,
    });
    assert.equal(
      beforeCandidates.some((c) => c.command === dshPy),
      false,
      "desktop-runtime discovery must not pick up managed Python from dsh-runtime",
    );

    const uvArchiveBytes = new TextEncoder().encode("fake-uv-archive-bytes");
    const uvArchiveSha256 = launcher.sha256Hex(uvArchiveBytes);
    const uvReleaseOverride = {
      filename: "uv-aarch64-apple-darwin.tar.gz",
      sha256: uvArchiveSha256,
    };

    const expectedDesktopPy = path.join(
      desktopRoot,
      "python",
      "cpython-3.12.14-macos-aarch64-none",
      "bin",
      "python3",
    );

    const provisioned = await launcher.provisionPrivatePythonWithUv({
      platform: "darwin",
      arch: "arm64",
      homeDir: home,
      runtimeDirSegments: desktopSegments,
      env: {},
      uvReleaseOverride,
      fetchImpl: /** @type {any} */ (async () => new Response(uvArchiveBytes, { status: 200 })),
      spawnImpl: /** @type {any} */ ((cmd, args, opts) => {
        if (cmd === "/usr/bin/tar") {
          const extractIdx = args.indexOf("-C");
          const extractDir = args[extractIdx + 1];
          assert.ok(
            extractDir.startsWith(desktopRoot),
            `uv staging extractDir must stay inside desktop-runtime: ${extractDir}`,
          );
          const uvDir = path.join(extractDir, "uv-aarch64-apple-darwin");
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(uvDir, { recursive: true, mode: 0o700 })
            .then(() => writeFile(path.join(uvDir, "uv"), "#!/bin/sh\n", { mode: 0o700 }))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (cmd === path.join(desktopRoot, "uv-bin", "uv") && args[0] === "--version") {
          return makeFakeChild({ code: 0, stdout: "uv 0.13.7\n" });
        }
        if (cmd === path.join(desktopRoot, "uv-bin", "uv") && args[0] === "python" && args[1] === "install") {
          assert.equal(opts.env.UV_PYTHON_INSTALL_DIR, path.join(desktopRoot, "python"));
          const child = new EventEmitter();
          child.stdout = new EventEmitter();
          child.stderr = new EventEmitter();
          child.kill = () => true;
          mkdir(path.dirname(expectedDesktopPy), { recursive: true, mode: 0o700 })
            .then(() => writeFile(expectedDesktopPy, "#!/bin/sh\n", { mode: 0o755 }))
            .then(() => child.emit("close", 0, null));
          return child;
        }
        if (cmd === path.join(desktopRoot, "uv-bin", "uv") && args[0] === "python" && args[1] === "find") {
          assert.equal(opts.env.UV_PYTHON_INSTALL_DIR, path.join(desktopRoot, "python"));
          return makeFakeChild({ code: 0, stdout: `${expectedDesktopPy}\n` });
        }
        if (args.includes("-c") && args[args.length - 1].includes("ensurepip")) {
          return makeFakeChild({
            code: 0,
            stdout: JSON.stringify({ version: [3, 12, 14], executable: expectedDesktopPy }) + "\n",
          });
        }
        return makeFakeChild({ code: 1, stderr: `unexpected spawn: ${cmd} ${args.join(" ")}` });
      }),
      codesignCheck: async () => ({ blocked: false, reason: "" }),
      stderrWrite: () => {},
    });

    assert.equal(provisioned.source, "managed");
    assert.equal((await lstat(path.join(desktopRoot, "uv-bin", "uv"))).isFile(), true);
    await assert.rejects(() => lstat(path.join(home, ".essay-writer", "dsh-runtime", "uv-bin")), {
      code: "ENOENT",
    });

    const afterCandidates = await launcher.discoverPythonCandidates({
      platform: "darwin",
      homeDir: home,
      runtimeDirSegments: desktopSegments,
      execPath: path.join(dir, "app", "Electron"),
      env: {},
      includeSystem: false,
    });
    assert.equal(afterCandidates[0]?.command, expectedDesktopPy);
    assert.equal(afterCandidates[0]?.source, "managed");
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});

test("installRuntimeOnly fails closed on invalid runtimeDirSegments, versionDirName, preserveDirNames, and symlinked custom roots", async () => {
  const dir = await mkdtemp(path.join(tmpdir(), "dsh-launcher-boundary-"));
  try {
    const home = path.join(dir, "home");
    await mkdir(home, { mode: 0o700 });
    const pkgRoot = await createFakePkgRoot(dir);

    let fetchCalled = false;
    let spawnCalled = false;
    const baseOpts = {
      pkgRoot,
      homeDir: home,
      platform: "darwin",
      arch: "arm64",
      env: {},
      fetchImpl: /** @type {any} */ (() => {
        fetchCalled = true;
        throw new Error("must not fetch on invalid inputs");
      }),
      spawnImpl: /** @type {any} */ (() => {
        spawnCalled = true;
        throw new Error("must not spawn on invalid inputs");
      }),
      stderrWrite: () => {},
    };

    const badSegments = [
      [],
      null,
      ".essay-writer/desktop-runtime",
      [""],
      [".essay-writer", ""],
      [".essay-writer", "."],
      [".essay-writer", ".."],
      [".essay-writer", "a/b"],
      [".essay-writer", "a\\b"],
      ["/absolute/path"],
      ["C:"],
      ["C:desktop-runtime"],
      [".essay-writer", "foo:bar"],
      [".essay-writer", "bad\x00name"],
      [".essay-writer", "bad\nname"],
      [".essay-writer", " padded "],
    ];
    for (const segs of badSegments) {
      await assert.rejects(
        () =>
          launcher.installRuntimeOnly({
            ...baseOpts,
            runtimeDirSegments: /** @type {any} */ (segs),
          }),
        /runtimeDirSegments/i,
        `expected rejection for runtimeDirSegments=${JSON.stringify(segs)}`,
      );
    }

    const badVersionDirNames = [
      "",
      null,
      123,
      ".",
      "..",
      "../v1.2.3",
      "v1.2.3/sub",
      "v1.2.3\\sub",
      "v1.2.3..4",
      "v1.2.3\x00",
      "v1.2.3\n",
      "C:v1.2.3",
      "1.2.3",
      "desktop-runtime",
      "v1.2.3-darwin-arm64-extra",
    ];
    for (const vdn of badVersionDirNames) {
      await assert.rejects(
        () =>
          launcher.installRuntimeOnly({
            ...baseOpts,
            versionDirName: /** @type {any} */ (vdn),
          }),
        /versionDirName/i,
        `expected rejection for versionDirName=${JSON.stringify(vdn)}`,
      );
    }

    const badPreserveLists = [
      "v1.2.3",
      null,
      123,
      {},
      [""],
      ["."],
      [".."],
      ["../v1.2.3"],
      ["v1.2.3/sub"],
      ["v1.2.3\\sub"],
      ["C:v1.2.3"],
      ["v1.2.3\x00"],
    ];
    for (const preserve of badPreserveLists) {
      await assert.rejects(
        () =>
          launcher.installRuntimeOnly({
            ...baseOpts,
            preserveDirNames: /** @type {any} */ (preserve),
          }),
        /preserveDirNames|Unsafe runtime path segment/i,
        `expected rejection for preserveDirNames=${JSON.stringify(preserve)}`,
      );
    }

    assert.equal(fetchCalled, false);
    assert.equal(spawnCalled, false);

    // Symlink at custom desktop-runtime segment must be refused.
    const outside = path.join(dir, "outside");
    await mkdir(outside, { mode: 0o700 });
    await mkdir(path.join(home, ".essay-writer"), { recursive: true, mode: 0o700 });
    await symlink(outside, path.join(home, ".essay-writer", "desktop-runtime"));
    await assert.rejects(
      () =>
        launcher.installRuntimeOnly({
          ...baseOpts,
          runtimeDirSegments: [".essay-writer", "desktop-runtime"],
          versionDirName: "v1.2.3-darwin-arm64",
        }),
      /symbolic link/i,
    );

    // Custom runtimeDirSegments lock timeout error names the custom runtime root.
    const lockHome = path.join(dir, "lock-home");
    await mkdir(lockHome, { mode: 0o700 });
    const lockRoot = await launcher.ensureConfinedDir(lockHome, [".essay-writer", "desktop-runtime"]);
    let now = 2_000_000;
    await writeFile(
      path.join(lockRoot, ".install.lock"),
      JSON.stringify({ pid: 4242, startedAtMs: now - 100, nonce: "live" }) + "\n",
      "utf8",
    );
    await assert.rejects(
      () =>
        launcher.installRuntimeOnly({
          ...baseOpts,
          homeDir: lockHome,
          runtimeDirSegments: [".essay-writer", "desktop-runtime"],
          versionDirName: "v1.2.3-darwin-arm64",
          nowFn: () => now,
          killFn: () => true,
          lockWaitTimeoutMs: 50,
          lockPollIntervalMs: 10,
          sleepFn: async () => {
            now += 60;
          },
        }),
      /~\/\.essay-writer\/desktop-runtime\/\.install\.lock/,
    );
  } finally {
    await rm(dir, { recursive: true, force: true });
  }
});
