// Builds a tiny GitHub Pages site that forwards every old address under
// /ssbmagazine/ to the same place on the new site (the Cloudflare Worker).
// Used by .github/workflows/pages.yml when the repository variable
// PAGES_REDIRECT_TO is set, e.g. https://ssbmagazine.ssbmagazine.workers.dev
//
//   PAGES_REDIRECT_TO=https://example.org node scripts/pages-redirect.mjs dist
//
// Old SPA routes keep their path (/ssbmagazine/read/2002/01 -> /read/2002/01).
// Old direct PDF links (/ssbmagazine/issues/YYYY/MM.pdf) go to /pdf/issues/...
// GitHub Pages serves 404.html for every unknown path, so one page covers all.

import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";

const target = (process.env.PAGES_REDIRECT_TO || "").trim().replace(/\/+$/, "");
const outDir = process.argv[2] || "dist";

if (!/^https:\/\/[a-z0-9.-]+(:\d+)?$/i.test(target)) {
  console.error("PAGES_REDIRECT_TO must be an https origin without a path, e.g. https://example.org");
  process.exit(1);
}

const base = "/ssbmagazine";
const html = `<!doctype html>
<html lang="te">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>సత్యసాయి బాలవికాస్ · Sathya Sai Balavikas</title>
<link rel="canonical" href="${target}/">
<script>
(function () {
  var p = location.pathname;
  if (p.indexOf(${JSON.stringify(base)}) === 0) p = p.slice(${base.length});
  if (!p) p = "/";
  if (/^\\/issues\\/.+\\.pdf$/i.test(p)) p = "/pdf" + p;
  location.replace(${JSON.stringify(target)} + p + location.search + location.hash);
})();
</script>
<meta http-equiv="refresh" content="2; url=${target}/">
<style>body{font-family:system-ui,sans-serif;margin:3rem auto;max-width:32rem;padding:0 1rem;line-height:1.5}</style>
</head>
<body>
<p>సత్యసాయి బాలవికాస్ పత్రిక కొత్త చిరునామాకు మారింది.</p>
<p>The Sathya Sai Balavikas magazine has moved.</p>
<p><a href="${target}/">${target.replace(/^https:\/\//, "")}</a></p>
</body>
</html>
`;

mkdirSync(outDir, { recursive: true });
for (const name of ["index.html", "404.html"]) writeFileSync(join(outDir, name), html);
writeFileSync(join(outDir, ".nojekyll"), "");
console.log(`pages-redirect: ${outDir}/index.html and 404.html forward to ${target}`);
