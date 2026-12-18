import { readdirSync, statSync, readFileSync, writeFileSync, mkdirSync, copyFileSync, existsSync } from "node:fs";
import { join, basename, resolve, dirname } from "node:path";
import { pathToFileURL } from "node:url";
import { getDocument, GlobalWorkerOptions } from "pdfjs-dist/legacy/build/pdf.mjs";
import { DOMMatrix, ImageData, Path2D } from "@napi-rs/canvas";

const root = resolve(dirname(new URL(import.meta.url).pathname.replace(/^\/([A-Za-z]:)/, "$1")), "..");
// Fix Windows path from file URL when run as scripts/*.mjs
const projectRoot = resolve(process.cwd());
GlobalWorkerOptions.workerSrc = pathToFileURL(
  join(projectRoot, "node_modules/pdfjs-dist/legacy/build/pdf.worker.mjs"),
).href;
Object.assign(globalThis, { DOMMatrix, ImageData, Path2D });

const extract = join(projectRoot, "_mls_extract");
const issuesDir = join(projectRoot, "public", "issues");
const resourcesDir = join(projectRoot, "public", "resources");
const duplicatesDir = join(projectRoot, "_mls_duplicates");
const stagingAssets = join(projectRoot, "public", "resources", "from-mls");

const months = {
  jan: 1,
  january: 1,
  feb: 2,
  february: 2,
  mar: 3,
  march: 3,
  apr: 4,
  april: 4,
  may: 5,
  jun: 6,
  june: 6,
  jul: 7,
  july: 7,
  aug: 8,
  august: 8,
  sep: 9,
  sept: 9,
  september: 9,
  oct: 10,
  october: 10,
  nov: 11,
  november: 11,
  dec: 12,
  december: 12,
};

function walk(dir, out = []) {
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

function parseIssue(name) {
  const n = name.toLowerCase().replace(/\.pdf$/i, "");
  let year = null;
  const fullYear = n.match(/(20\d{2})/);
  if (fullYear) year = Number(fullYear[1]);

  // patterns like may -13, june-13, oct 08, feb 11, sept 12
  if (!year) {
    const short = n.match(/(?:^|[^0-9])(0[2-9]|1[0-5])(?:[^0-9]|$)/);
    if (short) year = 2000 + Number(short[1]);
  }

  let month = null;
  const ordered = Object.entries(months).sort((a, b) => b[0].length - a[0].length);
  for (const [key, value] of ordered) {
    const re = new RegExp(`(?:^|[^a-z])${key}(?:[^a-z]|$)`);
    if (re.test(n)) {
      month = value;
      break;
    }
  }
  return { year, month };
}

function scorePreference(name, size, pages, coverish) {
  const n = name.toLowerCase();
  let s = 0;
  if (/web/.test(n)) s += 60;
  if (/final/.test(n)) s += 35;
  if (/print/.test(n)) s += 12;
  if (/mirror/.test(n)) s -= 8;
  if (/_1(\.|$)/.test(n)) s -= 25;
  if (/title/.test(n)) s -= 20;
  if (/cover pages/.test(n)) s -= 40;
  if (coverish) s -= 50;
  if (pages != null) s += Math.min(30, pages);
  s += Math.min(25, size / (400 * 1024));
  return s;
}

async function pageCount(pdfPath) {
  try {
    const data = new Uint8Array(readFileSync(pdfPath));
    const doc = await getDocument({ data, isEvalSupported: false, verbosity: 0 }).promise;
    const n = doc.numPages;
    await doc.destroy();
    return n;
  } catch {
    return null;
  }
}

function ensureDir(p) {
  mkdirSync(p, { recursive: true });
}

function copy(src, dest) {
  ensureDir(dirname(dest));
  copyFileSync(src, dest);
}

const files = walk(extract).filter(
  (p) => !p.endsWith(".zip") && !p.endsWith(".done") && !p.endsWith("_classification.json"),
);

const editions = {};
const coverImages = [];
const blessingImages = [];
const otherImages = [];
const coverPdfs = [];
const unknown = [];

for (const p of files) {
  const name = basename(p);
  const rel = p.slice(extract.length + 1);
  const size = statSync(p).size;
  const lower = name.toLowerCase();

  if (/\.(jpg|jpeg|png|tif|tiff)$/i.test(name)) {
    const item = { rel, name, size, src: p };
    if (/bless|swamy|swami/.test(lower)) blessingImages.push(item);
    else if (/cover|title|100th|bday|bal2|dsc_|magazine_cover|first b v/i.test(lower))
      coverImages.push(item);
    else otherImages.push(item);
    continue;
  }

  if (!/\.pdf$/i.test(name)) {
    unknown.push({ rel, name, size, src: p });
    continue;
  }

  const parsed = parseIssue(name);
  const pages = await pageCount(p);
  const namedCover =
    /cover pages/i.test(name) ||
    (/balavikas_title/i.test(name) && /cover/i.test(name));
  const coverish = namedCover || (pages != null && pages > 0 && pages <= 4);
  const entry = {
    rel,
    name,
    size,
    pages,
    year: parsed.year,
    month: parsed.month,
    coverish,
    src: p,
    score: scorePreference(name, size, pages, coverish),
  };

  if (coverish) coverPdfs.push(entry);

  if (!parsed.year || !parsed.month) {
    unknown.push(entry);
    continue;
  }

  const key = `${parsed.year}-${String(parsed.month).padStart(2, "0")}`;
  if (!editions[key]) editions[key] = [];
  editions[key].push(entry);
}

const picks = {};
const dups = {};
for (const [key, list] of Object.entries(editions)) {
  const ranked = [...list].sort((a, b) => {
    if (a.coverish !== b.coverish) return a.coverish ? 1 : -1;
    if (b.score !== a.score) return b.score - a.score;
    return (b.pages || 0) - (a.pages || 0);
  });
  picks[key] = ranked[0];
  if (ranked.length > 1) dups[key] = ranked;
}

// Existing issues already on site
const existing = new Set();
if (existsSync(issuesDir)) {
  for (const year of readdirSync(issuesDir)) {
    const yd = join(issuesDir, year);
    if (!statSync(yd).isDirectory()) continue;
    for (const f of readdirSync(yd)) {
      if (/^\d{2}\.pdf$/i.test(f)) existing.add(`${year}-${f.slice(0, 2)}`);
    }
  }
}

ensureDir(duplicatesDir);
ensureDir(stagingAssets);

const actions = [];
for (const [key, primary] of Object.entries(picks).sort()) {
  const [year, mm] = key.split("-");
  const destIssue = join(issuesDir, year, `${mm}.pdf`);
  const already = existing.has(key) || existsSync(destIssue);

  if (dups[key]) {
    const dupFolder = join(duplicatesDir, key);
    ensureDir(dupFolder);
    dups[key].forEach((item, i) => {
      const dest = join(dupFolder, `${key}_${i + 1}__${item.name.replace(/[^\w.\-]+/g, "_")}`);
      copy(item.src, dest);
    });
    actions.push({
      type: "duplicates",
      key,
      count: dups[key].length,
      primary: primary.name,
      pages: primary.pages,
    });
  }

  if (already) {
    actions.push({
      type: "skip-existing",
      key,
      reason: "already in public/issues",
      candidate: primary.name,
      pages: primary.pages,
    });
    continue;
  }

  // Don't install cover-only PDFs as the magazine
  if (primary.coverish && (primary.pages == null || primary.pages <= 4)) {
    actions.push({
      type: "skip-coverish",
      key,
      candidate: primary.name,
      pages: primary.pages,
    });
    continue;
  }

  copy(primary.src, destIssue);
  actions.push({
    type: "installed",
    key,
    from: primary.rel,
    pages: primary.pages,
    sizeKB: Math.round(primary.size / 1024),
  });
}

// Resource assets
function slugify(name) {
  return name
    .toLowerCase()
    .replace(/\.[^.]+$/, "")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-|-$/g, "")
    .slice(0, 80);
}

for (const item of blessingImages) {
  const ext = item.name.includes(".") ? item.name.slice(item.name.lastIndexOf(".")) : ".jpg";
  const dest = join(stagingAssets, "blessings", `${slugify(item.name)}${ext.toLowerCase()}`);
  copy(item.src, dest);
}
for (const item of coverImages) {
  const ext = item.name.includes(".") ? item.name.slice(item.name.lastIndexOf(".")) : ".jpg";
  const dest = join(stagingAssets, "cover-art", `${slugify(item.name)}${ext.toLowerCase()}`);
  copy(item.src, dest);
}
for (const item of coverPdfs) {
  const dest = join(stagingAssets, "cover-pdfs", `${slugify(item.name)}.pdf`);
  copy(item.src, dest);
}

const summary = {
  installed: actions.filter((a) => a.type === "installed"),
  skippedExisting: actions.filter((a) => a.type === "skip-existing"),
  skippedCoverish: actions.filter((a) => a.type === "skip-coverish"),
  duplicates: actions.filter((a) => a.type === "duplicates"),
  blessingImages: blessingImages.map((i) => i.name),
  coverImages: coverImages.map((i) => i.name),
  coverPdfs: coverPdfs.map((i) => ({ name: i.name, pages: i.pages, year: i.year, month: i.month })),
  unknown: unknown.map((i) => ({ name: i.name, pages: i.pages, year: i.year, month: i.month })),
  picks: Object.fromEntries(
    Object.entries(picks).map(([k, v]) => [
      k,
      { name: v.name, pages: v.pages, coverish: v.coverish, sizeKB: Math.round(v.size / 1024) },
    ]),
  ),
};

writeFileSync(join(projectRoot, "_mls_extract", "_organize-report.json"), JSON.stringify(summary, null, 2));
console.log(JSON.stringify({
  installed: summary.installed.length,
  skippedExisting: summary.skippedExisting.length,
  skippedCoverish: summary.skippedCoverish.length,
  dupGroups: summary.duplicates.length,
  blessings: blessingImages.length,
  coverImages: coverImages.length,
  coverPdfs: coverPdfs.length,
  unknown: unknown.length,
}, null, 2));
console.log("--- installed ---");
for (const a of summary.installed) console.log(a.key, a.pages + "p", a.sizeKB + "KB", a.from);
console.log("--- skipped existing ---");
for (const a of summary.skippedExisting) console.log(a.key, a.candidate);
console.log("--- unknown ---");
for (const u of summary.unknown) console.log(u.name, u.pages, u.year, u.month);
