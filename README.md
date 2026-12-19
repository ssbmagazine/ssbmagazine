# Sathya Sai Balavikas

Website for the Telugu monthly magazine's archive (React, Vite, TypeScript).

The site is moving to one **Cloudflare Worker** on the free plan (see [`worker/README.md`](worker/README.md)). It serves the built site, streams edition PDFs from a **private** R2 bucket and answers search from D1. The earlier GitHub Pages site stays up until the cut-over (see "Deploy").

## Local

```bash
npm install
npm run index-issues
npm run dev
```

`npm run dev` serves at `/`. A plain `npm run build` uses the `/ssbmagazine/` base path for GitHub Pages; the Worker build uses `/`.

To add an edition, put its PDF in `public/issues/YYYY/MM.pdf` (or a named slug for specials) and run `npm run index-issues` again. That rewrites `src/data/issues.json`. Cover thumbnails come from `scripts/covers/` (see [`scripts/covers/README.md`](scripts/covers/README.md)); an edition it has not covered yet gets its page 1 as the thumbnail.

## Edition PDFs

PDFs are never in git (not even Git LFS) and never published with the site: the Worker build leaves them out, and a GitHub Pages build has none. A local `npm run build` copies everything in `public/` into `dist/`, PDFs included, so never publish a locally built `dist/`.

- **Masters:** `public/issues/YYYY/<slug>.pdf`, local only (gitignored), never modified.
- **Web copies:** `public/issues-web/YYYY/<slug>.pdf` (gitignored), cropped and compressed by `scripts/pdf/process_batch.py`. See [`scripts/pdf/README.md`](scripts/pdf/README.md).
- **Storage:** the web copies are uploaded to the private R2 bucket `ssbmagazine-pdfs` under the key `issues/YYYY/<slug>.pdf`, from the project Mac with `wrangler` (`scripts/pdf/upload_r2.sh`). The bucket stays private: no `r2.dev` URL, no custom domain on the bucket and no R2 access keys.
- **Reading:** readers reach a PDF only through the Worker, at `/pdf/issues/YYYY/<slug>.pdf` on the site's own address. The Worker checks the key and refuses requests from other websites.

`VITE_PDF_BASE` sets where the reader fetches PDFs (`pdfUrl()` in `src/lib/issues.ts`):

| Build | `VITE_PDF_BASE` | PDF address |
| --- | --- | --- |
| Worker (`worker/scripts/build-site.mjs`) | `/pdf/` (set by the script) | `/pdf/issues/YYYY/<slug>.pdf`, same origin |
| `npm run dev`, or a build without it | unset | `public/issues-web/...` under the base path; works only where those local files exist |

Don't set it to a bucket address (the bucket is private) or to the Worker from another site, such as GitHub Pages (the Worker refuses PDF requests from other websites and sends no CORS headers).

Setting up the Cloudflare account is the editor's part: [`docs/cloudflare-setup.md`](docs/cloudflare-setup.md).

## Pages

- `/` — landing
- `/archive` — cover shelves by year
- `/archive/:year/:slug` — in-app PDF reader
- `/about`, `/subscribe`, `/resources`, `/search`

## Deploy

**Cloudflare (the target).** From `worker/`, `npx wrangler deploy` builds the site and deploys it together with the Worker. The first-time steps (bucket, upload, search data, smoke test) are in [`worker/README.md`](worker/README.md), "Deploying".

**GitHub Pages (until the cut-over).** `.github/workflows/pages.yml` builds on pushes and pull requests as a check, but deploys only when run by hand: **Actions → Deploy to GitHub Pages → Run workflow** on `main` or `master`. A new Pages build has no PDFs (they are no longer in git and `VITE_PDF_BASE` is unset), so its reader could not open any edition. Don't run that deploy before the cut-over; the live Pages site keeps its last deployed build.

If the workflow is run: under **Settings → Pages → Build and deployment**, **Source** must be **GitHub Actions** (not "Deploy from a branch"). On a branch source, GitHub serves the repo's raw `index.html`, which asks for `/src/main.tsx` and shows a blank page.

The Pages URL is `https://ssbmagazine.github.io/ssbmagazine/`.
