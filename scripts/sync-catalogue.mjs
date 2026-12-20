#!/usr/bin/env node
// Copies the series and authors catalogue from the search repo into the site:
//   ../ssbm-extraction-index-search/catalogue/out/catalogue.json
//     -> public/data/catalogue.json
// The Catalogue page fetches that static file when it opens.
//
//   npm run sync-catalogue                  # default source (repo next door)
//   npm run sync-catalogue -- path/to/catalogue.json
//   npm run sync-catalogue -- --check       # exit 1 if the site copy is out of date
//
// Build the source first in the search repo: python catalogue/build_catalogue.py
// The copy is byte-identical; the script only checks the shape it relies on
// (schema version 3, series / authors / contributions) and that every edition
// it names is in src/data/issues.json, so a link never points at a missing edition.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SITE = resolve(dirname(fileURLToPath(import.meta.url)), "..");
const DEFAULT_SOURCE = resolve(SITE, "..", "ssbm-extraction-index-search", "catalogue", "out", "catalogue.json");
const TARGET = resolve(SITE, "public", "data", "catalogue.json");
const ISSUES = resolve(SITE, "src", "data", "issues.json");
const SCHEMA_VERSION = 3;

const args = process.argv.slice(2);
const check = args.includes("--check");
const source = resolve(args.find((arg) => !arg.startsWith("--")) ?? DEFAULT_SOURCE);

function fail(message) {
  console.error(`sync-catalogue: ${message}`);
  process.exit(1);
}

if (!existsSync(source)) {
  fail(`${source} not found. Build it in the search repo (python catalogue/build_catalogue.py) or pass its path.`);
}

const raw = readFileSync(source);
let data;
try {
  data = JSON.parse(raw.toString("utf8"));
} catch (err) {
  fail(`${source} is not valid JSON (${err.message}).`);
}

if (data?.version !== SCHEMA_VERSION) {
  fail(`expected catalogue schema version ${SCHEMA_VERSION}, found ${data?.version}. Update src/lib/catalogue.ts first.`);
}
for (const key of ["series", "authors", "contributions"]) {
  if (!Array.isArray(data[key])) fail(`"${key}" is missing or not a list.`);
}

const editions = new Set(JSON.parse(readFileSync(ISSUES, "utf8")).map((issue) => issue.id));
const unknown = new Set();
for (const group of [data.series, data.authors, data.contributions]) {
  for (const item of group) {
    for (const entry of item.entries ?? []) {
      if (!editions.has(entry.edition)) unknown.add(entry.edition);
      if (!Number.isInteger(entry.page) || entry.page < 1) fail(`${item.id}: entry ${entry.ref} has no valid page.`);
    }
  }
}
if (unknown.size) {
  console.warn(
    `sync-catalogue: ${unknown.size} edition(s) not in src/data/issues.json (their entries show without a link): ${[...unknown].sort().join(", ")}`,
  );
}

const current = existsSync(TARGET) ? readFileSync(TARGET) : null;
const same = current !== null && current.equals(raw);
const shown = relative(SITE, TARGET);

if (check) {
  if (!same) fail(`${shown} differs from ${source}. Run npm run sync-catalogue.`);
  console.log(`${shown} is up to date.`);
  process.exit(0);
}

if (same) {
  console.log(`${shown} is already up to date.`);
} else {
  mkdirSync(dirname(TARGET), { recursive: true });
  writeFileSync(TARGET, raw);
  const kb = (raw.length / 1024).toFixed(0);
  console.log(
    `Wrote ${shown} (${kb} KB): ${data.series.length} series, ${data.authors.length} named authors, ` +
      `${data.contributions.reduce((n, c) => n + (c.entries?.length ?? 0), 0)} individual contributions, ` +
      `${data.source?.editions ?? "?"} editions.`,
  );
}
