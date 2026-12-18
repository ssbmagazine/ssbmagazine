#!/usr/bin/env node
// Builds the SPA for the Worker into worker/.site-dist:
//   - base "/" (VITE_BASE) and edition PDFs from /pdf/ (VITE_PDF_BASE);
//   - the git-tracked files of public/, without issues/ and issues-web/
//     (PDFs come from R2). Untracked or ignored files (raw archive material,
//     temp files) are never published; GitHub Pages builds from git too;
//   - _headers with the security headers for static assets, including the
//     CSP hash of the inline theme script in index.html;
//   - .assetsignore so no PDF is ever uploaded as a public asset.
//
// Wrangler runs this before `wrangler dev` and `wrangler deploy`
// (build.command in wrangler.jsonc). The GitHub Pages build is unchanged.
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { copyFileSync, existsSync, mkdirSync, readFileSync, readdirSync, statSync, writeFileSync } from "node:fs";
import { dirname, join, relative, resolve, sep } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseOriginList, securityHeaders } from "../src/security.ts";

const WORKER = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SITE = resolve(WORKER, "..");
const OUT = join(WORKER, ".site-dist");
const PUBLIC = join(SITE, "public");
// Top-level public/ folders that never go to the asset store.
const EXCLUDED_DIRS = new Set(["issues", "issues-web"]);
const MAX_ASSET_BYTES = 25 * 1024 * 1024;
const MAX_ASSETS = 20_000;

async function readVars() {
  try {
    const { unstable_readConfig } = await import("wrangler");
    const config = unstable_readConfig({ config: join(WORKER, "wrangler.jsonc") }, { hideWarnings: true });
    return config.vars ?? {};
  } catch (err) {
    console.warn(`build-site: could not read wrangler.jsonc vars (${err}); using defaults`);
    return {};
  }
}

function inlineScriptHashes(html) {
  const hashes = [];
  const re = /<script(?![^>]*\bsrc\s*=)[^>]*>([\s\S]*?)<\/script>/gi;
  for (const match of html.matchAll(re)) {
    if (match[1].trim() === "") continue;
    hashes.push(`sha256-${createHash("sha256").update(match[1], "utf8").digest("base64")}`);
  }
  return hashes;
}

function headersBlock(pattern, headers) {
  return [pattern, ...Object.entries(headers).map(([k, v]) => `  ${k}: ${v}`)].join("\n");
}

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) walk(path, out);
    else out.push(path);
  }
  return out;
}

/** public/ files tracked by git, relative to public/ ("/" separated). */
function trackedPublicFiles() {
  try {
    const out = execFileSync("git", ["-C", SITE, "ls-files", "-z", "--", "public"], {
      encoding: "utf8",
      maxBuffer: 64 * 1024 * 1024,
    });
    return out
      .split("\0")
      .filter(Boolean)
      .map((p) => p.replace(/^public\//, ""));
  } catch (err) {
    console.error(`build-site: cannot list git-tracked files in public/ (${err.message}).`);
    console.error("build-site: build from a git checkout so only committed files are published.");
    process.exit(1);
  }
}

const isExcluded = (rel) => {
  const parts = rel.split("/");
  const name = parts.at(-1);
  return EXCLUDED_DIRS.has(parts[0]) || name === ".DS_Store" || name.toLowerCase().endsWith(".pdf");
};

const viteEntry = join(SITE, "node_modules", "vite", "dist", "node", "index.js");
if (!existsSync(viteEntry)) {
  console.error(`build-site: Vite not found. Run \`npm ci\` in ${SITE} first.`);
  process.exit(1);
}
const { build } = await import(pathToFileURL(viteEntry).href);

process.env.VITE_BASE = "/";
process.env.VITE_PDF_BASE = "/pdf/";
await build({
  root: SITE,
  configFile: join(SITE, "vite.config.ts"),
  mode: "production",
  logLevel: "warn",
  build: { outDir: OUT, emptyOutDir: true, copyPublicDir: false },
});

let copied = 0;
let skipped = 0;
const tracked = new Set(trackedPublicFiles());
for (const rel of tracked) {
  const src = join(PUBLIC, ...rel.split("/"));
  if (isExcluded(rel) || !existsSync(src)) {
    skipped++;
    continue;
  }
  if (statSync(src).size > MAX_ASSET_BYTES) {
    console.warn(`build-site: skipping ${rel} (over the 25 MiB static asset limit)`);
    skipped++;
    continue;
  }
  const dest = join(OUT, ...rel.split("/"));
  mkdirSync(dirname(dest), { recursive: true });
  copyFileSync(src, dest);
  copied++;
}
const untracked = existsSync(PUBLIC)
  ? walk(PUBLIC)
      .map((f) => relative(PUBLIC, f).split(sep).join("/"))
      .filter((rel) => !tracked.has(rel) && !isExcluded(rel))
  : [];
if (untracked.length) {
  console.warn(
    `build-site: ${untracked.length} untracked or ignored file(s) in public/ were NOT published ` +
      `(commit them to publish), e.g. ${untracked.slice(0, 3).join(", ")}`,
  );
}

const vars = await readVars();
const allowedOrigins = parseOriginList(process.env.ALLOWED_ORIGINS ?? vars.ALLOWED_ORIGINS);
const html = readFileSync(join(OUT, "index.html"), "utf8");
const hashes = inlineScriptHashes(html);

const headers = [
  "# Generated by worker/scripts/build-site.mjs; do not edit.",
  "# Static assets only: responses from the Worker (/api, /pdf) set their own headers.",
  headersBlock("/*", securityHeaders("html", allowedOrigins, hashes)),
  headersBlock("/assets/*", { "Cache-Control": "public, max-age=31536000, immutable" }),
  "",
].join("\n");
writeFileSync(join(OUT, "_headers"), headers);
writeFileSync(
  join(OUT, ".assetsignore"),
  "# Edition PDFs are served from R2 by the Worker, never as public assets.\n*.pdf\n",
);

const files = walk(OUT).filter((f) => !f.endsWith(`${sep}_headers`) && !f.endsWith(`${sep}.assetsignore`));
const bytes = files.reduce((n, f) => n + statSync(f).size, 0);
if (files.length > MAX_ASSETS) {
  console.error(`build-site: ${files.length} files exceeds the ${MAX_ASSETS} asset limit`);
  process.exit(1);
}
console.log(
  `build-site: ${files.length} files, ${(bytes / 1e6).toFixed(1)} MB in ${relative(SITE, OUT)} ` +
    `(public/: ${copied} tracked files copied, ${skipped} skipped, ${untracked.length} untracked left out; ` +
    `${hashes.length} inline script hash(es); ` +
    `frame/link origins: ${allowedOrigins.length ? allowedOrigins.join(" ") : "self only"})`,
);
