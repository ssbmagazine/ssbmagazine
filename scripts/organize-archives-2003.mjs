import { readdirSync, statSync, readFileSync, mkdirSync, copyFileSync, writeFileSync, existsSync, unlinkSync, renameSync } from "node:fs";
import { join, basename, dirname, resolve, extname } from "node:path";
import { pathToFileURL } from "node:url";
import { getDocument, GlobalWorkerOptions } from "pdfjs-dist/legacy/build/pdf.mjs";
import { DOMMatrix, ImageData, Path2D } from "@napi-rs/canvas";

const root = resolve(process.cwd());
GlobalWorkerOptions.workerSrc = pathToFileURL(
  join(root, "node_modules/pdfjs-dist/legacy/build/pdf.worker.mjs"),
).href;
Object.assign(globalThis, { DOMMatrix, ImageData, Path2D });

const archiveRoot = join(root, "_mls_extract", "ARCHIVES_2003", "ARCHIVES 2003 onwards");
const issuesDir = join(root, "public", "issues");
const titleDir = join(root, "public", "resources", "from-mls", "title-covers");
const coverArtDir = join(root, "public", "resources", "from-mls", "cover-art");
const blessingsDir = join(root, "public", "resources", "from-mls", "blessings");
const oldCoverPdfs = join(root, "public", "resources", "from-mls", "cover-pdfs");
const dupsDir = join(root, "_mls_duplicates");

const months = {
  jan: 1, january: 1, feb: 2, february: 2, mar: 3, march: 3, apr: 4, april: 4,
  may: 5, jun: 6, june: 6, jul: 7, july: 7, aug: 8, august: 8,
  sep: 9, sept: 9, september: 9, oct: 10, october: 10, nov: 11, november: 11,
  dec: 12, december: 12,
};

function walk(dir, out = []) {
  if (!existsSync(dir)) return out;
  for (const name of readdirSync(dir)) {
    const p = join(dir, name);
    if (statSync(p).isDirectory()) walk(p, out);
    else out.push(p);
  }
  return out;
}

function ensureDir(p) {
  mkdirSync(p, { recursive: true });
}

function copy(src, dest) {
  ensureDir(dirname(dest));
  copyFileSync(src, dest);
}

function parseYearMonth(name) {
  const n = name.toLowerCase().replace(/\.pdf$/i, "");
  let year = null;
  const y4 = n.match(/(20\d{2})/);
  if (y4) year = Number(y4[1]);
  if (!year) {
    const y2 = n.match(/(?:^|[^0-9])(0[3-9]|1\d|2[0-6])(?:[^0-9]|$)/);
    if (y2) year = 2000 + Number(y2[1]);
  }
  let month = null;
  for (const [k, v] of Object.entries(months).sort((a, b) => b[0].length - a[0].length)) {
    if (new RegExp(`(?:^|[^a-z])${k}(?:[^a-z]|$)`).test(n)) {
      month = v;
      break;
    }
  }
  return { year, month };
}

function isTitle(name) {
  const n = name.toLowerCase();
  return /title|titles|cover pages|center spread/.test(n) && !/print copy|final proof|final print|colour|color|magazine/.test(n.replace(/title/g, ""));
}

function isTitleLoose(name) {
  const n = name.toLowerCase();
  return /\btitle\b|\btitles\b|balavikas_title|cover pages/.test(n);
}

function isSpecial(name) {
  return /special/i.test(name);
}

function score(name, size, pages, titleish) {
  const n = name.toLowerCase();
  let s = 0;
  if (/final/.test(n)) s += 40;
  if (/print/.test(n)) s += 15;
  if (/colour|color/.test(n)) s += 20;
  if (/web/.test(n)) s += 25;
  if (/proof/.test(n)) s += 10;
  if (/copy of/.test(n)) s -= 15;
  if (/second proof|third proof/.test(n)) s -= 10;
  if (/\(1\)/.test(n)) s -= 20;
  if (titleish) s -= 80;
  if (pages != null) s += Math.min(40, pages);
  s += Math.min(20, size / (500 * 1024));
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

function existingIssue(year, month) {
  return existsSync(join(issuesDir, String(year), `${String(month).padStart(2, "0")}.pdf`));
}

function skipYear(year) {
  // User: ignore 2002; 2004/2005 already populated from earlier drop
  return year === 2002 || year === 2004 || year === 2005;
}

const files = walk(archiveRoot).filter((p) => /\.pdf$/i.test(p));
const editions = {};
const titles = [];
const specials = [];
const report = { installed: [], titles: [], specials: [], skipped: [], dups: [] };

for (const p of files) {
  const name = basename(p);
  const rel = p.slice(archiveRoot.length + 1);
  const size = statSync(p).size;
  const pages = await pageCount(p);
  const { year, month } = parseYearMonth(name);
  const titleish = isTitleLoose(name) || (pages != null && pages > 0 && pages <= 4);
  const entry = { src: p, name, rel, size, pages, year, month, titleish, score: score(name, size, pages, titleish) };

  if (titleish) {
    titles.push(entry);
    continue;
  }

  if (isSpecial(name) && (!month || /special issue/i.test(name))) {
    specials.push(entry);
    continue;
  }

  if (!year || !month) {
    report.skipped.push({ reason: "unparsed", name, pages, year, month });
    continue;
  }

  if (skipYear(year)) {
    report.skipped.push({ reason: "skip-year", name, year, month });
    continue;
  }

  const key = `${year}-${String(month).padStart(2, "0")}`;
  if (!editions[key]) editions[key] = [];
  editions[key].push(entry);
}

for (const [key, list] of Object.entries(editions)) {
  const ranked = [...list].sort((a, b) => b.score - a.score || (b.pages || 0) - (a.pages || 0));
  const primary = ranked[0];
  const [ys, ms] = key.split("-");
  const year = Number(ys);
  const month = Number(ms);

  if (ranked.length > 1) {
    const folder = join(dupsDir, key);
    ensureDir(folder);
    ranked.forEach((item, i) => {
      copy(item.src, join(folder, `${key}_${i + 1}__${item.name.replace(/[^\w.\-]+/g, "_")}`));
    });
    report.dups.push({ key, count: ranked.length, primary: primary.name });
  }

  if (existingIssue(year, month)) {
    report.skipped.push({ reason: "exists", key, name: primary.name, pages: primary.pages });
    continue;
  }

  if (primary.pages != null && primary.pages <= 4) {
    titles.push(primary);
    report.skipped.push({ reason: "too-short-as-issue", key, name: primary.name, pages: primary.pages });
    continue;
  }

  const dest = join(issuesDir, ys, `${ms}.pdf`);
  copy(primary.src, dest);
  report.installed.push({ key, from: primary.rel, pages: primary.pages, sizeKB: Math.round(primary.size / 1024) });
}

// Special issues as named PDFs
for (const item of specials) {
  const { year, month } = item;
  let slug = "special";
  const n = item.name.toLowerCase();
  if (/gurutarangini|gurus/.test(n)) slug = "special-gurutarangini";
  else if (/140/.test(n)) slug = "special-140-pages";
  else if (month) slug = `special-${String(month).padStart(2, "0")}`;
  else if (year) slug = `special-${year}`;

  const y = year || 2025;
  const dest = join(issuesDir, String(y), `${slug}.pdf`);
  if (existsSync(dest)) {
    report.skipped.push({ reason: "special-exists", name: item.name });
    continue;
  }
  if (item.pages != null && item.pages <= 4) {
    titles.push(item);
    continue;
  }
  copy(item.src, dest);
  report.specials.push({ year: y, slug, from: item.rel, pages: item.pages });
}

// Organize ALL title/cover PDFs (old + new) into title-covers/YYYY-MM.pdf
ensureDir(titleDir);
const allTitles = [
  ...titles,
  ...walk(oldCoverPdfs).filter((p) => /\.pdf$/i.test(p)).map((p) => ({
    src: p,
    name: basename(p),
    pages: null,
    year: parseYearMonth(basename(p)).year,
    month: parseYearMonth(basename(p)).month,
    size: statSync(p).size,
  })),
];

const titleByKey = {};
for (const t of allTitles) {
  let { year, month } = t;
  if (!year || !month) {
    const parsed = parseYearMonth(t.name);
    year = parsed.year;
    month = parsed.month;
  }
  const key = year && month ? `${year}-${String(month).padStart(2, "0")}` : `misc-${basename(t.name).replace(/[^\w.\-]+/g, "_").slice(0, 60)}`;
  const prev = titleByKey[key];
  if (!prev || (t.size || 0) > (prev.size || 0)) titleByKey[key] = { ...t, year, month, key };
}

for (const [key, t] of Object.entries(titleByKey)) {
  const destName = key.startsWith("misc-") ? `${key}.pdf` : `${key}-title.pdf`;
  const dest = join(titleDir, destName);
  copy(t.src, dest);
  report.titles.push({ key, dest: destName, from: t.name, pages: t.pages });
}

writeFileSync(join(root, "_mls_extract", "_archives-2003-report.json"), JSON.stringify(report, null, 2));
console.log(JSON.stringify({
  installed: report.installed.length,
  specials: report.specials.length,
  titlesOrganized: report.titles.length,
  dups: report.dups.length,
  skipped: report.skipped.length,
}, null, 2));
console.log("--- installed ---");
for (const a of report.installed) console.log(a.key, a.pages + "p", a.sizeKB + "KB", a.from);
console.log("--- specials ---");
for (const a of report.specials) console.log(a.year, a.slug, a.pages + "p", a.from);
console.log("--- skipped sample ---");
for (const a of report.skipped.slice(0, 40)) console.log(a.reason, a.key || "", a.name || "", a.pages || "");
