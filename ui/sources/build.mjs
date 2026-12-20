import { mkdir, readFile, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { build } from "esbuild";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const repoRoot = path.resolve(__dirname, "..", "..");
const srcDir = path.join(__dirname, "src");
const outFile = path.join(repoRoot, "src", "essay_ui", "assets", "sources.html");

function escapeInlineScript(js) {
  return js.replace(/<\/script/gi, "<\\/script").replace(/<!--/g, "<\\!--");
}

function escapeInlineStyle(css) {
  return css.replace(/<\/style/gi, "<\\/style");
}

async function main() {
  const [template, jsResult, cssResult] = await Promise.all([
    readFile(path.join(srcDir, "index.html"), "utf8"),
    build({
      entryPoints: [path.join(srcDir, "main.ts")],
      bundle: true,
      minify: true,
      sourcemap: false,
      metafile: false,
      legalComments: "none",
      format: "iife",
      target: "es2020",
      write: false,
      logLevel: "silent",
      define: {
        "process.env.NODE_ENV": '"production"',
      },
    }),
    build({
      entryPoints: [path.join(srcDir, "styles.css")],
      bundle: true,
      minify: true,
      sourcemap: false,
      metafile: false,
      legalComments: "none",
      write: false,
      logLevel: "silent",
    }),
  ]);

  const jsCode = jsResult.outputFiles[0]?.text ?? "";
  const cssCode = cssResult.outputFiles[0]?.text ?? "";
  if (!jsCode) {
    throw new Error("esbuild produced empty JavaScript output");
  }
  if (!cssCode) {
    throw new Error("esbuild produced empty CSS output");
  }

  const styleToken = "/*__INLINE_STYLES__*/";
  const scriptToken = "/*__INLINE_SCRIPT__*/";
  if (!template.includes(styleToken) || !template.includes(scriptToken)) {
    throw new Error("index.html is missing required inline asset placeholders");
  }

  const html = template
    .replace(styleToken, () => escapeInlineStyle(cssCode.trim()))
    .replace(scriptToken, () => escapeInlineScript(jsCode.trim()));

  const output = html.endsWith("\n") ? html : `${html}\n`;
  if (process.argv.includes("--check")) {
    let existing = "";
    try {
      existing = await readFile(outFile, "utf8");
    } catch {
      console.error(
        "src/essay_ui/assets/sources.html is missing. Run: node ui/sources/build.mjs",
      );
      process.exitCode = 1;
      return;
    }
    if (existing !== output) {
      console.error(
        "src/essay_ui/assets/sources.html is out of date. Run: node ui/sources/build.mjs",
      );
      process.exitCode = 1;
      return;
    }
    console.log("src/essay_ui/assets/sources.html is up to date.");
    return;
  }

  await mkdir(path.dirname(outFile), { recursive: true });
  await writeFile(outFile, output, "utf8");
}

main().catch((err) => {
  console.error(err instanceof Error ? err.message : String(err));
  process.exitCode = 1;
});
