#!/usr/bin/env node
// Copies edition PDFs into the LOCAL R2 bucket used by `wrangler dev`
// (Miniflare state under .wrangler/). Files are only read.
//
//   node scripts/seed-local-r2.mjs                 web copies from public/issues-web/
//   node scripts/seed-local-r2.mjs --masters       masters from public/issues/
//   node scripts/seed-local-r2.mjs --year 2002     one year only
//   node scripts/seed-local-r2.mjs --persist-to DIR
//
// Keys mirror src/data/issues.json: issues/YYYY/<slug>.pdf
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { getPlatformProxy } from "wrangler";

const WORKER = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const SITE = resolve(WORKER, "..");
const args = process.argv.slice(2);
const opt = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const year = opt("--year");
const persistTo = opt("--persist-to");
const sourceDir = join(SITE, "public", args.includes("--masters") ? "issues" : "issues-web");

const issues = JSON.parse(readFileSync(join(SITE, "src", "data", "issues.json"), "utf8"));
const proxy = await getPlatformProxy({
  configPath: join(WORKER, "wrangler.jsonc"),
  // Same layout as `wrangler dev --persist-to DIR` (DIR/v3).
  persist: persistTo ? { path: join(resolve(persistTo), "v3") } : true,
});

let stored = 0;
let missing = 0;
try {
  for (const issue of issues) {
    if (year && String(issue.year) !== year) continue;
    const key = issue.pdf; // issues/YYYY/<slug>.pdf
    const file = join(sourceDir, key.replace(/^issues\//, ""));
    if (!existsSync(file)) {
      missing++;
      continue;
    }
    await proxy.env.PDFS.put(key, readFileSync(file), {
      httpMetadata: { contentType: "application/pdf" },
    });
    stored++;
  }
} finally {
  await proxy.dispose();
}
console.log(`Local R2: stored ${stored} PDF(s) from ${sourceDir}; ${missing} not found there.`);
