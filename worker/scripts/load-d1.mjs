#!/usr/bin/env node
// Loads the SQL written by scripts/export_d1.py into D1, in order.
//
//   node scripts/load-d1.mjs                     local D1 (default)
//   node scripts/load-d1.mjs --persist-to DIR    local D1 in another state dir
//   node scripts/load-d1.mjs --dir PATH          export directory (default .d1-export)
//   node scripts/load-d1.mjs --remote            the deployed D1 (after deploy steps in README)
//   node scripts/load-d1.mjs --remote --reviewed=<data_version>
//                                                after a person has checked privacy_review.json
//   node scripts/load-d1.mjs --check [--reviewed=<data_version>]
//                                                only run the remote-load checks, load nothing
//   --search-repo PATH / --series-json PATH      where the catalogue's series.json is (the
//                                                running-text policy check; default the sibling repo)
//
// Before a remote load the export's manifest is checked: an export made with
// a local-only option (--unsafe-include-all-authors, --keep-bylines,
// --keep-source-ids) is always refused; files changed since the export are
// refused (SQL files and privacy_review.json); and open privacy review items
// need a confirmation tied to this export: --reviewed=<data_version> (the
// manifest's meta.data_version), or a reviewed.json next to the export
// holding {"data_version": ..., "privacy_review_sha256": ...}. A new export
// has a new data_version, so an old confirmation never passes it. The export
// must also have been made with the list of people to hide
// (catalogue/authors.local.json, "visibility": "hidden"; names are shown by
// default, only children's names are hidden), and the independent privacy sweep
// (scripts/privacy_sweep.py, run by export_d1.py) must have written a
// sweep.json for this very 02_data.sql with no findings, of every kind it
// checks today (SWEEP_KINDS). The running-text policy the export applied
// (manifest privacy.running_text_policy) must be the one the catalogue's
// series.json sets in settings.running_text_names ("children_and_hidden",
// the names-shown policy, = keep; "unnamed" = blank; --series-json PATH, default
// <--search-repo>/catalogue/series.json): one switch for both.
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
// What privacy_sweep.py must have checked (an older sweep.json lacks some).
const SWEEP_KINDS = [
  "child_names", "local_names", "marker_pairs", "marker_lines", "child_named", "kin_named",
  "child_lists", "prize_titles", "contacts",
];
// settings.running_text_names in series.json -> the export's running_text_policy.adults.
const RUNNING_TEXT_NAMES = { children_and_hidden: "keep", children_and_uncleared: "keep", unnamed: "blank" };

const args = process.argv.slice(2);
const opt = (name) => {
  const i = args.indexOf(name);
  return i >= 0 ? args[i + 1] : undefined;
};
const remote = args.includes("--remote");
const checkOnly = args.includes("--check");
/** --reviewed=<v> or --reviewed <v>; a bare --reviewed gives "". */
function reviewedArg() {
  for (let i = 0; i < args.length; i++) {
    if (args[i].startsWith("--reviewed=")) return args[i].slice("--reviewed=".length).trim();
    if (args[i] === "--reviewed") return (args[i + 1] && !args[i + 1].startsWith("--") ? args[i + 1] : "").trim();
  }
  return null;
}
const reviewed = reviewedArg();
const dir = resolve(WORKER, opt("--dir") ?? ".d1-export");
const searchRepo = resolve(WORKER, opt("--search-repo") ?? "../../ssbm-extraction-index-search");
const seriesJson = resolve(WORKER, opt("--series-json") ?? join(searchRepo, "catalogue", "series.json"));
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
    if (!existsSync(path) || sha256(path) !== sha) {
      refuse(`${name} differs from the export recorded in manifest.json; re-run export_d1.py.`);
    }
  }
  if (!manifest.files_sha256) refuse("manifest.json has no file hashes (old export); re-run export_d1.py.");
  const privacy = manifest.privacy;
  if (!privacy) refuse("manifest.json has no privacy section (old export); re-run export_d1.py.");
  const residual = privacy.residual;
  if (!residual) refuse("manifest.json has no privacy residual (old export); re-run export_d1.py.");
  const left = Object.entries(residual).filter(([, n]) => n !== 0);
  if (left.length) {
    refuse(`the privacy scrub left ${left.map(([k, n]) => `${n} ${k.replaceAll("_", " ")}`).join(", ")}.`);
  }
  if (manifest.contact_details?.left) refuse(`${manifest.contact_details.left} contact detail(s) left in the export.`);
  if (!privacy.local_authors?.loaded) {
    refuse(
      "this export was made without catalogue/authors.local.json, so the people it hides were not blanked. " +
        "Re-run export_d1.py where that file is (or with --local-authors PATH).",
    );
  }
  checkRunningText(privacy);
  checkSweep(manifest);
  const reviewPath = join(dir, "privacy_review.json");
  if (privacy.review_items > 0) {
    if (!manifest.privacy_review_sha256) refuse("manifest.json has no privacy_review_sha256 (old export); re-run export_d1.py.");
    if (!existsSync(reviewPath) || sha256(reviewPath) !== manifest.privacy_review_sha256) {
      refuse("privacy_review.json differs from the export recorded in manifest.json; re-run export_d1.py.");
    }
    const how = confirmation(meta.data_version, manifest.privacy_review_sha256);
    if (!how) {
      refuse(
        `${privacy.review_items} place(s) listed in ${reviewPath} need a person's check before a public ` +
          `import (${JSON.stringify(privacy.review_reasons)}; read them in review.html next to it). ` +
          `Check them (or decide the policy for them), then confirm this export: --reviewed=${meta.data_version}, ` +
          `or a reviewed.json next to it with {"data_version": "${meta.data_version}", ` +
          `"privacy_review_sha256": "${manifest.privacy_review_sha256}"}.`,
      );
    }
    console.log(`load-d1: privacy review confirmed (${how}).`);
  }
  console.log(`load-d1: privacy checks passed (data_version ${meta.data_version}; ${privacy.review_items} review item(s)).`);
}

/** The export applied the running-text policy series.json sets (one switch). */
function checkRunningText(privacy) {
  const policy = privacy.running_text_policy;
  if (!policy?.adults) refuse("manifest.json has no running_text_policy (old export); re-run export_d1.py.");
  if (!existsSync(seriesJson)) {
    refuse(`no ${seriesJson} to check the running-text policy against; pass --series-json PATH (or --search-repo PATH).`);
  }
  let setting;
  try {
    setting = JSON.parse(readFileSync(seriesJson, "utf8"))?.settings?.running_text_names;
  } catch {
    refuse(`${seriesJson} is not valid JSON.`);
  }
  if (setting !== undefined && !(setting in RUNNING_TEXT_NAMES)) {
    refuse(`${seriesJson}: settings.running_text_names must be one of ${Object.keys(RUNNING_TEXT_NAMES).join(", ")}.`);
  }
  const want = setting === undefined ? "keep" : RUNNING_TEXT_NAMES[setting];
  if (policy.adults !== want) {
    refuse(
      `this export's policy for adults named in running text is "${policy.adults}" (from ${policy.from}), but ` +
        `series.json sets running_text_names "${setting ?? "(unset)"}" (= ${want}). Re-run export_d1.py ` +
        "without --running-text-adults, or change the setting in series.json.",
    );
  }
}

/** The independent sweep (privacy_sweep.py) must match this export and have found nothing. */
function checkSweep(manifest) {
  const path = join(dir, "sweep.json");
  if (!existsSync(path)) {
    refuse("no sweep.json next to the export. Run: python3 scripts/privacy_sweep.py <path to ssbm_archive.db>");
  }
  let sweep;
  try {
    sweep = JSON.parse(readFileSync(path, "utf8"));
  } catch {
    refuse("sweep.json is not valid JSON; re-run scripts/privacy_sweep.py.");
  }
  const dataVersion = manifest.meta?.data_version;
  if (sweep?.data_version !== dataVersion || sweep?.data_sha256 !== manifest.files_sha256?.["02_data.sql"]) {
    refuse(`sweep.json checked another export; re-run scripts/privacy_sweep.py for data_version ${dataVersion}.`);
  }
  if (sweep.reference?.local_names == null) {
    refuse("sweep.json was made without catalogue/authors.local.json; re-run it with --local-authors PATH.");
  }
  const missing = SWEEP_KINDS.filter((k) => typeof sweep.findings?.[k] !== "number");
  if (missing.length) refuse(`sweep.json does not check ${missing.join(", ")} (old sweep); re-run scripts/privacy_sweep.py.`);
  const found = Object.entries(sweep.findings ?? {}).filter(([, n]) => n !== 0);
  if (!sweep.findings || found.length || sweep.ok !== true) {
    const what = found.map(([k, n]) => `${n} ${k.replaceAll("_", " ")}`).join(", ") || "something";
    refuse(`the independent privacy sweep found ${what} (article ids in ${path}). Fix the export rules and re-export.`);
  }
  console.log("load-d1: independent privacy sweep clean.");
}

function sha256(path) {
  return createHash("sha256").update(readFileSync(path)).digest("hex");
}

/**
 * How the reviewer confirmed this export, or null. --reviewed must name the
 * data_version; reviewed.json must name it and the review list's SHA-256.
 */
function confirmation(dataVersion, reviewSha) {
  if (reviewed !== null) {
    if (reviewed === "") refuse(`--reviewed needs the data_version it confirms: --reviewed=${dataVersion}`);
    if (reviewed !== dataVersion) {
      refuse(`--reviewed=${reviewed} confirms another export; this one is data_version ${dataVersion}. Review its list first.`);
    }
    return `--reviewed=${dataVersion}`;
  }
  const file = join(dir, "reviewed.json");
  if (!existsSync(file)) return null;
  let doc;
  try {
    doc = JSON.parse(readFileSync(file, "utf8"));
  } catch {
    refuse("reviewed.json is not valid JSON.");
  }
  if (doc?.data_version !== dataVersion) {
    refuse(`reviewed.json confirms another export (data_version ${doc?.data_version}); this one is ${dataVersion}.`);
  }
  if (doc?.privacy_review_sha256 !== reviewSha) {
    refuse(`reviewed.json names another review list; this export's privacy_review.json has SHA-256 ${reviewSha}.`);
  }
  return "reviewed.json";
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
