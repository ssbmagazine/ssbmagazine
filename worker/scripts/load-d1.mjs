#!/usr/bin/env node
// Loads the SQL written by scripts/export_d1.py into D1, in order.
//
//   node scripts/load-d1.mjs                     local D1 (default)
//   node scripts/load-d1.mjs --persist-to DIR    local D1 in another state dir
//   node scripts/load-d1.mjs --dir PATH          export directory (default .d1-export)
//   node scripts/load-d1.mjs --remote            the deployed D1 (after deploy steps in README)
//   node scripts/load-d1.mjs --remote --reviewed after a person has checked privacy_review.json
//   node scripts/load-d1.mjs --check [--reviewed] only run the remote-load checks, load nothing
//
// Before a remote load the export's manifest is checked: an export made with
// a local-only option (--unsafe-include-all-authors, --keep-bylines,
// --keep-source-ids) is always refused; files changed since the export are
// refused; and open privacy review items need --reviewed.
//
// Each file runs as one `wrangler d1 execute --file` call.
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const WORKER = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DATABASE = "ssbmagazine-search";
const FILES = ["01_tables.sql", "02_data.sql", "03_fts.sql", "04_fts_trigram.sql"];

const args = process.argv.slice(2);
const opt = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const remote = args.includes("--remote");
const checkOnly = args.includes("--check");
const reviewed = args.includes("--reviewed");
const dir = resolve(WORKER, opt("--dir") ?? ".d1-export");
const persistTo = opt("--persist-to");

function refuse(message) {
  console.error(`load-d1: ${message}`);
  process.exit(1);
}

if (!existsSync(join(dir, "02_data.sql"))) {
  refuse(`no export in ${dir}. Run: python3 scripts/export_d1.py <path to ssbm_archive.db>`);
}

/** Checks that an export may go into the public (remote) database. */
function checkForRemote() {
  const manifestPath = join(dir, "manifest.json");
  if (!existsSync(manifestPath)) refuse("no manifest.json next to the SQL files; re-run export_d1.py.");
  const manifest = JSON.parse(readFileSync(manifestPath, "utf8"));
  const meta = manifest.meta ?? {};
  const unsafe = manifest.unsafe_options ?? [];
  if (unsafe.length || /UNSAFE/.test(`${meta.authors} ${meta.bylines} ${meta.article_ids}`)) {
    refuse(
      `this export was made with ${unsafe.join(" ") || "a local-only option"} for local checks. ` +
        "It may contain children's names and is never loaded into a remote database.",
    );
  }
  for (const [name, sha] of Object.entries(manifest.files_sha256 ?? {})) {
    const path = join(dir, name);
    if (!existsSync(path) || createHash("sha256").update(readFileSync(path)).digest("hex") !== sha) {
      refuse(`${name} differs from the export recorded in manifest.json; re-run export_d1.py.`);
    }
  }
  if (!manifest.files_sha256) refuse("manifest.json has no file hashes (old export); re-run export_d1.py.");
  const privacy = manifest.privacy;
  if (!privacy) refuse("manifest.json has no privacy section (old export); re-run export_d1.py.");
  const residual = privacy.residual ?? {};
  if (residual.grade_lines || residual.blanked_names) {
    refuse(`the privacy scrub left ${residual.grade_lines} grade line(s) and ${residual.blanked_names} name(s).`);
  }
  if (privacy.review_items > 0 && !reviewed) {
    refuse(
      `${privacy.review_items} place(s) listed in ${join(dir, "privacy_review.json")} need a person to check ` +
        `them for children's names before a public import (${JSON.stringify(privacy.review_reasons)}). ` +
        "Check them (or decide the policy for them), then run again with --reviewed.",
    );
  }
  console.log(
    `load-d1: privacy checks passed (data_version ${meta.data_version}; ` +
      `${privacy.review_items} review item(s) ${privacy.review_items ? "confirmed with --reviewed" : ""}).`,
  );
}

if (remote || checkOnly) checkForRemote();
if (checkOnly) process.exit(0);

const wrangler = join(WORKER, "node_modules", ".bin", "wrangler");
let rowsWritten = 0;
let rowsKnown = false;
for (const name of FILES) {
  const file = join(dir, name);
  if (!existsSync(file)) {
    console.log(`skip ${name} (not in export)`);
    continue;
  }
  const cmd = ["d1", "execute", DATABASE, remote ? "--remote" : "--local", "--file", file, "--json", "--yes"];
  if (!remote && persistTo) cmd.push("--persist-to", resolve(persistTo));
  const started = Date.now();
  const run = spawnSync(wrangler, cmd, {
    cwd: WORKER,
    encoding: "utf8",
    maxBuffer: 256 * 1024 * 1024,
    env: { ...process.env, WRANGLER_SEND_METRICS: "false", WRANGLER_HIDE_BANNER: "true" },
  });
  if (run.status !== 0) {
    console.error(run.stdout.slice(-4000));
    console.error(run.stderr.slice(-4000));
    refuse(`failed on ${name}`);
  }
  let written = null;
  try {
    const results = JSON.parse(run.stdout);
    for (const r of Array.isArray(results) ? results : [results]) {
      if (r?.meta?.rows_written !== undefined) written = (written ?? 0) + Number(r.meta.rows_written);
    }
  } catch {
    /* output without per-statement meta */
  }
  if (written !== null) {
    rowsWritten += written;
    rowsKnown = true;
  }
  const seconds = ((Date.now() - started) / 1000).toFixed(1);
  console.log(`${name}: ok in ${seconds} s, rows written ${written ?? "not reported"}`);
}
console.log(
  `Done (${remote ? "remote" : "local"}). Rows written: ` +
    (rowsKnown ? String(rowsWritten) : "not reported (local Wrangler does not count them; D1 does on --remote)"),
);
