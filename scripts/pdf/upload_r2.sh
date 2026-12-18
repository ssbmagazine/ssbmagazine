#!/usr/bin/env bash
# Upload public/issues-web → R2 bucket, preserving issues/YYYY/MM.pdf keys.
# Requires: wrangler logged in, or AWS CLI with R2 S3 credentials.
#
# Usage:
#   export R2_BUCKET=ssbmagazine-pdfs
#   bash scripts/pdf/upload_r2.sh
#   YEARS="2002 2003" bash scripts/pdf/upload_r2.sh

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
WEB="${ROOT}/public/issues-web"
BUCKET="${R2_BUCKET:-ssbmagazine-pdfs}"
YEARS_FILTER="${YEARS:-}"

if [[ ! -d "$WEB" ]]; then
  echo "Missing $WEB — run process_batch.py first" >&2
  exit 1
fi

if ! command -v npx >/dev/null; then
  echo "npx required for wrangler uploads" >&2
  exit 1
fi

count=0
while IFS= read -r -d '' file; do
  rel="${file#$WEB/}"
  year="${rel%%/*}"
  if [[ -n "$YEARS_FILTER" ]]; then
    skip=1
    for y in $YEARS_FILTER; do
      [[ "$year" == "$y" ]] && skip=0
    done
    [[ "$skip" -eq 1 ]] && continue
  fi
  key="issues/${rel}"
  echo "put ${key}"
  npx --yes wrangler r2 object put "${BUCKET}/${key}" --file="$file" --remote
  count=$((count + 1))
done < <(find "$WEB" -type f -name '*.pdf' -print0 | sort -z)

echo "Uploaded ${count} objects to ${BUCKET}"
