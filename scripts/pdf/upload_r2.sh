#!/usr/bin/env bash
# Upload public/issues-web → private R2 bucket, keeping issues/YYYY/<slug>.pdf keys.
# Requires a `wrangler login` session. No R2 access keys are needed: the bucket
# stays private and only the Worker reads it.
#
# Usage (from worker/, so npx uses that folder's wrangler):
#   cd worker
#   R2_BUCKET=ssbmagazine-pdfs bash ../scripts/pdf/upload_r2.sh
#   YEARS="2002 2003" R2_BUCKET=ssbmagazine-pdfs bash ../scripts/pdf/upload_r2.sh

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
