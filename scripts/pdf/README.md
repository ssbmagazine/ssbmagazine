# PDF web pipeline (trim + compress)

## Why

GitHub Pages cannot hold a full magazine archive. Masters stay offline;
**web-optimized** copies are trimmed and compressed, then served from
**Cloudflare R2**. The SPA stays on Pages.

## Layout

```
scripts/pdf/
  geometry.py          # ink pad / framed bbox (from print_merge ideas)
  profiles.json        # era trim policies
  audit_archive.py     # measure all issues → output/audit.json
  trim_issue.py        # masters → public/issues-web/
  compress_web.py      # visually-lossless image + optional qpdf
  process_batch.py     # audit → trim → compress for --year
  output/              # audits, previews, review queue, stats
public/issues/         # MASTER copies (local only; gitignored *.pdf)
public/issues-web/     # WEB copies for upload to R2 (gitignored)
```

## Dependencies

```bash
pip install -r scripts/pdf/requirements.txt
# optional: install qpdf for extra structural compression
```

## Commands

```bash
# Full audit
python scripts/pdf/audit_archive.py

# Sample year with QA previews (before/after PNGs)
python scripts/pdf/process_batch.py --year 2002 --preview --limit 2

# Process years for upload
python scripts/pdf/process_batch.py --year 2002 --year 2003 --year 2004

# Trim / compress alone
python scripts/pdf/trim_issue.py --year 2025 --preview
python scripts/pdf/compress_web.py --year 2025
```

Human gate: open `scripts/pdf/output/trim_previews/` and
`scripts/pdf/output/review_queue.json` before trusting a profile for a whole era.

## Site wiring

Issue PDFs resolve via `VITE_PDF_BASE` (see `src/lib/issues.ts` → `pdfUrl`).

| Mode | `VITE_PDF_BASE` | Where files live |
|------|-----------------|------------------|
| Local dev | unset / empty | `public/issues-web/` (trimmed); masters stay in `public/issues/` |
| Production | `https://pdfs.example.com/` | R2 public bucket |

Covers and brand assets still use the Pages `BASE_URL`.

GitHub Actions: set repository variable/secret `VITE_PDF_BASE` and pass it into
`npm run build` (see `.github/workflows/pages.yml`).

## Cloudflare R2 setup

1. Cloudflare dashboard → R2 → Create bucket (e.g. `ssbmagazine-pdfs`).
2. Settings → Public access → Custom domain (e.g. `pdfs.yourdomain.com`)
   or enable `r2.dev` subdomain for bring-up.
3. CORS allow the Pages origin, e.g.:

```json
[
  {
    "AllowedOrigins": ["https://ssbmagazine.github.io"],
    "AllowedMethods": ["GET", "HEAD"],
    "AllowedHeaders": ["*"],
    "ExposeHeaders": ["Accept-Ranges", "Content-Length", "Content-Range", "ETag"],
    "MaxAgeSeconds": 86400
  }
]
```

4. Upload web tree mirroring catalog paths:

```bash
# Example with wrangler (after npx wrangler login)
npx wrangler r2 object put ssbmagazine-pdfs/issues/2002/01.pdf --file=public/issues-web/2002/01.pdf --remote

# Or bulk with rclone / AWS CLI (S3-compatible endpoint)
# aws s3 sync public/issues-web/ s3://ssbmagazine-pdfs/issues/ --endpoint-url https://<ACCOUNT_ID>.r2.cloudflarestorage.com
```

5. Set `VITE_PDF_BASE=https://pdfs.yourdomain.com/` (trailing slash) and rebuild/deploy Pages.

## Masters

Keep unprocessed PDFs outside git (NAS/drive). Regenerate `issues-web` anytime
with `process_batch.py`. Optional: deposit masters at Internet Archive later as
a cultural mirror (not the reader CDN).

## Quality note

Served copies are **trimmed** (bleed removed) plus light structural deflate.
In-place image XObject rewrite is **disabled** — it blackened photo pages
(CMYK / soft masks). Safer image downsampling can be added later as a
full page-rebuild step. Early text-light years mainly gain from trim.
